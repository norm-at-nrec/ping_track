#!/usr/bin/env python3
"""Track Linux ping timings and append them to a CSV file."""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import math
import re
import signal
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from humanfriendly import format_size
from rich.console import Console
from rich.console import Group
from rich.live import Live
from rich.table import Table


CSV_FIELDS = [
    "target_ip",
    "ping_started_at",
    "ping_returned_at",
    "duration_ms",
]

WIFI_FIELDS = [
    "sampled_at",
    "interface",
    "ssid",
    "frequency_mhz",
    "signal_dbm",
    "tx_bitrate",
    "rx_bitrate",
    "rx_bytes",
    "tx_bytes",
    "rx_packets",
    "tx_packets",
    "rx_errors",
    "tx_errors",
    "rx_dropped",
    "tx_dropped",
]


@dataclass(frozen=True)
class Config:
    ip_addresses: list[str]
    timeout_ms: int
    ping_interval_s: float
    csv_flush_interval_s: float
    csv_file: Path
    wifi_interface: str | None
    wifi_stats_interval_s: float
    wifi_csv_file: Path


class CsvBuffer:
    def __init__(self, csv_file: Path, fieldnames: list[str]) -> None:
        self.csv_file = csv_file
        self.fieldnames = fieldnames
        self._rows: list[dict[str, str]] = []
        self._lock = asyncio.Lock()

    async def add(self, row: dict[str, str]) -> None:
        async with self._lock:
            self._rows.append(row)

    async def flush(self) -> int:
        async with self._lock:
            if not self._rows:
                return 0
            rows = self._rows
            self._rows = []

        self.csv_file.parent.mkdir(parents=True, exist_ok=True)
        write_header = not self.csv_file.exists() or self.csv_file.stat().st_size == 0

        with self.csv_file.open("a", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=self.fieldnames)
            if write_header:
                writer.writeheader()
            writer.writerows(rows)

        return len(rows)


class PingStatus:
    def __init__(self, ip_addresses: list[str]) -> None:
        self._rows: dict[str, dict[str, str]] = {
            ip_address: {
                "target_ip": ip_address,
                "ping_started_at": "",
                "ping_returned_at": "",
                "duration_ms": "",
            }
            for ip_address in ip_addresses
        }
        self._lock = asyncio.Lock()

    async def update(self, row: dict[str, str]) -> None:
        async with self._lock:
            self._rows[row["target_ip"]] = row

    async def table(self) -> Table:
        async with self._lock:
            rows = list(self._rows.values())

        table = Table(title="Latest Ping Results", expand=True)
        table.add_column("Target IP", style="cyan", no_wrap=True)
        table.add_column("Started", no_wrap=True)
        table.add_column("Returned", no_wrap=True)
        table.add_column("Duration", justify="right", no_wrap=True)
        table.add_column("Status", no_wrap=True)

        for row in rows:
            returned_at = row["ping_returned_at"]
            duration_ms = row["duration_ms"]
            if not row["ping_started_at"]:
                status = "[dim]waiting[/dim]"
                returned_at = "-"
                duration = "-"
            elif returned_at:
                status = "[green]returned[/green]"
                duration = f"{duration_ms} ms"
            else:
                status = "[red]unreachable[/red]"
                returned_at = "-"
                duration = "-"

            table.add_row(
                row["target_ip"],
                row["ping_started_at"] or "-",
                returned_at,
                duration,
                status,
            )

        return table


class WifiStatus:
    def __init__(self, interface: str | None) -> None:
        self._row = self._empty_row(interface or "")
        self._lock = asyncio.Lock()

    def _empty_row(self, interface: str) -> dict[str, str]:
        return {
            "sampled_at": "",
            "interface": interface,
            "ssid": "",
            "frequency_mhz": "",
            "signal_dbm": "",
            "tx_bitrate": "",
            "rx_bitrate": "",
            "rx_bytes": "",
            "tx_bytes": "",
            "rx_packets": "",
            "tx_packets": "",
            "rx_errors": "",
            "tx_errors": "",
            "rx_dropped": "",
            "tx_dropped": "",
        }

    async def update(self, row: dict[str, str]) -> None:
        async with self._lock:
            self._row = row

    async def table(self) -> Table:
        async with self._lock:
            row = dict(self._row)

        table = Table(title="Latest Wi-Fi Stats", expand=True)
        table.add_column("Interface", style="cyan", no_wrap=True)
        table.add_column("SSID", no_wrap=True)
        table.add_column("Signal", justify="right", no_wrap=True)
        table.add_column("TX Rate", justify="right", no_wrap=True)
        table.add_column("RX Rate", justify="right", no_wrap=True)
        table.add_column("RX/TX Bytes", justify="right", no_wrap=True)
        table.add_column("Errors", justify="right", no_wrap=True)
        table.add_column("Dropped", justify="right", no_wrap=True)
        table.add_column("Age", justify="right", no_wrap=True)

        if not row["interface"]:
            table.add_row(
                "-",
                "-",
                "-",
                "-",
                "-",
                "-",
                "-",
                "-",
                "[yellow]not configured[/yellow]",
            )
            return table

        rx_tx_bytes = format_pair(
            human_readable_bytes(row["rx_bytes"]),
            human_readable_bytes(row["tx_bytes"]),
        )
        errors = format_pair(row["rx_errors"], row["tx_errors"])
        dropped = format_pair(row["rx_dropped"], row["tx_dropped"])
        signal = f'{row["signal_dbm"]} dBm' if row["signal_dbm"] else "-"

        table.add_row(
            row["interface"],
            row["ssid"] or "-",
            signal,
            compact_bitrate(row["tx_bitrate"]),
            compact_bitrate(row["rx_bitrate"]),
            rx_tx_bytes,
            errors,
            dropped,
            sample_age(row["sampled_at"]),
        )
        return table


def load_config(path: Path) -> Config:
    with path.open(encoding="utf-8") as handle:
        raw: dict[str, Any] = json.load(handle)

    ip_addresses = raw.get("ip_address", [])
    if not isinstance(ip_addresses, list) or not all(
        isinstance(ip_address, str) for ip_address in ip_addresses
    ):
        raise ValueError("config value 'ip_address' must be a list of strings")
    if not ip_addresses:
        raise ValueError("config value 'ip_address' must contain at least one address")

    timeout_ms = int(raw.get("timeout_ms", int(raw.get("timeout_s", 30)) * 1000))
    if timeout_ms <= 0:
        raise ValueError("config value 'timeout_ms' must be greater than 0")

    ping_interval_s = float(raw.get("ping_interval_s", 5))
    if ping_interval_s <= 0:
        raise ValueError("config value 'ping_interval_s' must be greater than 0")

    csv_flush_interval_s = float(raw.get("csv_flush_interval_s", 60))
    if csv_flush_interval_s <= 0:
        raise ValueError("config value 'csv_flush_interval_s' must be greater than 0")

    csv_file = Path(raw.get("csv_file", "data/ping_times.csv"))
    if not csv_file.is_absolute():
        csv_file = path.parent / csv_file

    wifi_interface = raw.get("wifi_interface", "")
    if wifi_interface is None:
        wifi_interface = ""
    if not isinstance(wifi_interface, str):
        raise ValueError("config value 'wifi_interface' must be a string")
    wifi_interface = wifi_interface.strip() or detect_wifi_interface()

    wifi_stats_interval_s = float(raw.get("wifi_stats_interval_s", 5))
    if wifi_stats_interval_s <= 0:
        raise ValueError("config value 'wifi_stats_interval_s' must be greater than 0")

    wifi_csv_file = Path(raw.get("wifi_csv_file", "data/wifi_stats.csv"))
    if not wifi_csv_file.is_absolute():
        wifi_csv_file = path.parent / wifi_csv_file

    return Config(
        ip_addresses=ip_addresses,
        timeout_ms=timeout_ms,
        ping_interval_s=ping_interval_s,
        csv_flush_interval_s=csv_flush_interval_s,
        csv_file=csv_file,
        wifi_interface=wifi_interface,
        wifi_stats_interval_s=wifi_stats_interval_s,
        wifi_csv_file=wifi_csv_file,
    )


def timestamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def format_pair(left: str, right: str) -> str:
    if not left and not right:
        return "-"
    return f"{left or '-'}/{right or '-'}"


def compact_bitrate(value: str) -> str:
    if not value:
        return "-"
    parts = value.split()
    if len(parts) < 2:
        return value
    return " ".join(parts[:2])


def human_readable_bytes(value: str) -> str:
    if not value:
        return ""
    try:
        return format_size(int(value), binary=True)
    except ValueError:
        return value


def sample_age(sampled_at: str) -> str:
    if not sampled_at:
        return "[dim]waiting[/dim]"
    try:
        sampled = datetime.fromisoformat(sampled_at)
    except ValueError:
        return "-"

    seconds = max(0, round((datetime.now().astimezone() - sampled).total_seconds()))
    return f"{seconds}s ago"


def detect_wifi_interface() -> str | None:
    wireless_path = Path("/proc/net/wireless")
    if wireless_path.exists():
        for line in wireless_path.read_text(encoding="utf-8").splitlines()[2:]:
            if ":" in line:
                return line.split(":", 1)[0].strip()
    return None


async def command_stdout(*args: str, timeout_s: float = 2) -> str:
    try:
        process = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        stdout, _ = await asyncio.wait_for(process.communicate(), timeout=timeout_s)
    except (OSError, asyncio.TimeoutError):
        return ""
    if process.returncode != 0:
        return ""
    return stdout.decode("utf-8", errors="replace")


def parse_iw_link(output: str) -> dict[str, str]:
    stats = {
        "ssid": "",
        "frequency_mhz": "",
        "signal_dbm": "",
        "tx_bitrate": "",
        "rx_bitrate": "",
    }

    for raw_line in output.splitlines():
        line = raw_line.strip()
        if line.startswith("SSID:"):
            stats["ssid"] = line.split(":", 1)[1].strip()
        elif line.startswith("freq:"):
            stats["frequency_mhz"] = line.split(":", 1)[1].strip()
        elif line.startswith("signal:"):
            match = re.search(r"(-?\d+(?:\.\d+)?)", line)
            if match:
                stats["signal_dbm"] = match.group(1)
        elif line.startswith("tx bitrate:"):
            stats["tx_bitrate"] = line.split(":", 1)[1].strip()
        elif line.startswith("rx bitrate:"):
            stats["rx_bitrate"] = line.split(":", 1)[1].strip()

    return stats


def read_interface_counters(interface: str) -> dict[str, str]:
    stats_path = Path("/sys/class/net") / interface / "statistics"
    counters = {
        "rx_bytes": "",
        "tx_bytes": "",
        "rx_packets": "",
        "tx_packets": "",
        "rx_errors": "",
        "tx_errors": "",
        "rx_dropped": "",
        "tx_dropped": "",
    }
    for counter in counters:
        counter_path = stats_path / counter
        try:
            counters[counter] = counter_path.read_text(encoding="utf-8").strip()
        except OSError:
            pass
    return counters


async def sample_wifi(interface: str, buffer: CsvBuffer, status: WifiStatus) -> None:
    iw_output = await command_stdout("iw", "dev", interface, "link")
    row = {
        "sampled_at": timestamp(),
        "interface": interface,
        **parse_iw_link(iw_output),
        **read_interface_counters(interface),
    }
    await buffer.add(row)
    await status.update(row)


async def ping_once(
    target_ip: str, timeout_ms: int, buffer: CsvBuffer, status: PingStatus
) -> None:
    started_at = timestamp()
    start_time = asyncio.get_running_loop().time()
    timeout_s = timeout_ms / 1000
    ping_timeout_s = max(1, math.ceil(timeout_s))

    try:
        process = await asyncio.create_subprocess_exec(
            "ping",
            "-c",
            "1",
            "-W",
            str(ping_timeout_s),
            target_ip,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )

        try:
            return_code = await asyncio.wait_for(process.wait(), timeout=timeout_s)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            return_code = 1
    except OSError:
        return_code = 1

    if return_code == 0:
        duration_ms = round((asyncio.get_running_loop().time() - start_time) * 1000, 3)
        row = {
            "target_ip": target_ip,
            "ping_started_at": started_at,
            "ping_returned_at": timestamp(),
            "duration_ms": f"{duration_ms:.3f}",
        }
    else:
        row = {
            "target_ip": target_ip,
            "ping_started_at": started_at,
            "ping_returned_at": "",
            "duration_ms": "",
        }

    await buffer.add(row)
    await status.update(row)


async def ping_scheduler(
    config: Config,
    buffer: CsvBuffer,
    status: PingStatus,
    stop_event: asyncio.Event,
) -> None:
    pending: set[asyncio.Task[None]] = set()

    try:
        while not stop_event.is_set():
            for target_ip in config.ip_addresses:
                task = asyncio.create_task(
                    ping_once(target_ip, config.timeout_ms, buffer, status)
                )
                pending.add(task)
                task.add_done_callback(pending.discard)

            try:
                await asyncio.wait_for(stop_event.wait(), timeout=config.ping_interval_s)
            except asyncio.TimeoutError:
                pass
    finally:
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


async def flush_scheduler(config: Config, buffer: CsvBuffer, stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(
                stop_event.wait(), timeout=config.csv_flush_interval_s
            )
        except asyncio.TimeoutError:
            await buffer.flush()


async def wifi_scheduler(
    config: Config,
    buffer: CsvBuffer,
    status: WifiStatus,
    stop_event: asyncio.Event,
) -> None:
    if not config.wifi_interface:
        return

    while not stop_event.is_set():
        await sample_wifi(config.wifi_interface, buffer, status)
        try:
            await asyncio.wait_for(
                stop_event.wait(), timeout=config.wifi_stats_interval_s
            )
        except asyncio.TimeoutError:
            pass


async def display_scheduler(
    ping_status: PingStatus, wifi_status: WifiStatus, stop_event: asyncio.Event
) -> None:
    console = Console()
    with Live(
        Group(await ping_status.table(), await wifi_status.table()),
        console=console,
        refresh_per_second=2,
    ) as live:
        while not stop_event.is_set():
            live.update(Group(await ping_status.table(), await wifi_status.table()))
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=0.5)
            except asyncio.TimeoutError:
                pass
        live.update(Group(await ping_status.table(), await wifi_status.table()))


def install_signal_handlers(stop_event: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop_event.set)


async def run(config: Config, show_ui: bool = True) -> None:
    stop_event = asyncio.Event()
    install_signal_handlers(stop_event)
    buffer = CsvBuffer(config.csv_file, CSV_FIELDS)
    wifi_buffer = CsvBuffer(config.wifi_csv_file, WIFI_FIELDS)
    status = PingStatus(config.ip_addresses)
    wifi_status = WifiStatus(config.wifi_interface)
    console = Console()

    console.print(
        f"Tracking {len(config.ip_addresses)} IP(s); writing CSV rows to "
        f"{config.csv_file}"
    )
    if config.wifi_interface:
        console.print(
            f"Tracking Wi-Fi interface {config.wifi_interface}; writing CSV rows to "
            f"{config.wifi_csv_file}"
        )
    else:
        console.print(
            "[yellow]No Wi-Fi interface configured or auto-detected; "
            "skipping wifi_stats.csv.[/yellow]"
        )

    ping_task = asyncio.create_task(ping_scheduler(config, buffer, status, stop_event))
    flush_task = asyncio.create_task(flush_scheduler(config, buffer, stop_event))
    wifi_task = asyncio.create_task(
        wifi_scheduler(config, wifi_buffer, wifi_status, stop_event)
    )
    wifi_flush_task = asyncio.create_task(
        flush_scheduler(config, wifi_buffer, stop_event)
    )
    display_task = (
        asyncio.create_task(display_scheduler(status, wifi_status, stop_event))
        if show_ui
        else None
    )

    await stop_event.wait()
    tasks = [ping_task, flush_task, wifi_task, wifi_flush_task]
    if display_task is not None:
        tasks.append(display_task)
    await asyncio.gather(*tasks, return_exceptions=True)
    flushed = await buffer.flush()
    wifi_flushed = await wifi_buffer.flush()
    console.print(
        f"Stopped. Flushed {flushed} ping row(s) and "
        f"{wifi_flushed} Wi-Fi row(s)."
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Track ping timing data in a CSV file.")
    parser.add_argument(
        "-c",
        "--config",
        default="config.json",
        type=Path,
        help="Path to the JSON config file.",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Disable the live terminal UI and write plain container-friendly logs.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    config = load_config(args.config)
    asyncio.run(run(config, show_ui=not args.headless))


if __name__ == "__main__":
    main()
