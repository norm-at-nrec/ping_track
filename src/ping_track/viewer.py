from __future__ import annotations

import argparse
import bisect
import csv
import math
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from flask import Flask
from flask import jsonify
from flask import render_template
from flask import request


PACKAGE_ROOT = Path(__file__).resolve().parent
DEFAULT_PING_CSV = Path("data/ping_times.csv")
DEFAULT_WIFI_CSV = Path("data/wifi_stats.csv")

METRICS = {
    "signal_dbm": {"label": "Signal dBm", "unit": "dBm"},
    "tx_bitrate": {"label": "TX bitrate", "unit": "MBit/s"},
    "rx_bitrate": {"label": "RX bitrate", "unit": "MBit/s"},
}


@dataclass(frozen=True)
class WifiSample:
    ts: float
    ssid: str
    signal_dbm: float | None
    tx_bitrate: float | None
    rx_bitrate: float | None


@dataclass(frozen=True)
class PingSample:
    ts: float
    target_ip: str
    duration_ms: float
    ssid: str


class MeanBucket:
    def __init__(self) -> None:
        self.count = 0
        self.total = 0.0
        self.min_value = math.inf
        self.max_value = -math.inf

    def add(self, value: float) -> None:
        self.count += 1
        self.total += value
        self.min_value = min(self.min_value, value)
        self.max_value = max(self.max_value, value)

    def as_dict(self) -> dict[str, float | int]:
        return {
            "count": self.count,
            "avg": self.total / self.count,
            "min": self.min_value,
            "max": self.max_value,
        }


class TelemetryStore:
    def __init__(self, ping_csv: Path, wifi_csv: Path) -> None:
        self.ping_csv = ping_csv
        self.wifi_csv = wifi_csv
        self.wifi_samples: list[WifiSample] = []
        self.ping_samples: list[PingSample] = []
        self.wifi_times: list[float] = []
        self.ping_times: list[float] = []
        self.ssids: list[str] = []
        self.targets: list[str] = []
        self.start_ms = 0.0
        self.end_ms = 0.0
        self.reload()

    def reload(self) -> None:
        self.wifi_samples = sorted(self._load_wifi(), key=lambda sample: sample.ts)
        self.wifi_times = [sample.ts for sample in self.wifi_samples]
        self.ping_samples = sorted(self._load_pings(), key=lambda sample: sample.ts)
        self.ping_times = [sample.ts for sample in self.ping_samples]

        times = [sample.ts for sample in self.wifi_samples] + [
            sample.ts for sample in self.ping_samples
        ]
        self.start_ms = min(times) if times else 0.0
        self.end_ms = max(times) if times else 0.0
        self.ssids = sorted(
            {sample.ssid for sample in self.wifi_samples if sample.ssid}
            | {sample.ssid for sample in self.ping_samples if sample.ssid}
        )
        self.targets = sorted({sample.target_ip for sample in self.ping_samples})

    def meta(self) -> dict[str, Any]:
        return {
            "start": self.start_ms,
            "end": self.end_ms,
            "metrics": METRICS,
            "ssids": self.ssids,
            "targets": self.targets,
            "pingCount": len(self.ping_samples),
            "wifiCount": len(self.wifi_samples),
        }

    def timeline(
        self,
        start_ms: float,
        end_ms: float,
        metric: str,
        width: int,
        targets: set[str] | None = None,
    ) -> dict[str, Any]:
        metric = metric if metric in METRICS else "signal_dbm"
        start_ms = max(self.start_ms, start_ms)
        end_ms = min(self.end_ms, end_ms)
        if end_ms <= start_ms:
            end_ms = start_ms + 1

        max_points = max(250, min(width * 3, 4500))
        bucket_ms = max(1.0, (end_ms - start_ms) / max_points)
        ping_buckets: dict[tuple[int, str, str], MeanBucket] = {}
        wifi_buckets: dict[tuple[int, str], MeanBucket] = {}

        ping_start = bisect.bisect_left(self.ping_times, start_ms)
        for sample in self.ping_samples[ping_start:]:
            if sample.ts > end_ms:
                break
            if targets is not None and sample.target_ip not in targets:
                continue
            index = int((sample.ts - start_ms) / bucket_ms)
            ping_buckets.setdefault((index, sample.ssid, sample.target_ip), MeanBucket()).add(
                sample.duration_ms
            )

        wifi_start = bisect.bisect_left(self.wifi_times, start_ms)
        for sample in self.wifi_samples[wifi_start:]:
            if sample.ts > end_ms:
                break
            value = getattr(sample, metric)
            if value is None or not sample.ssid:
                continue
            index = int((sample.ts - start_ms) / bucket_ms)
            wifi_buckets.setdefault((index, sample.ssid), MeanBucket()).add(value)

        return {
            "start": start_ms,
            "end": end_ms,
            "bucketMs": bucket_ms,
            "metric": metric,
            "metricInfo": METRICS[metric],
            "targets": sorted(targets) if targets is not None else self.targets,
            "ping": self._ping_bucket_payload(ping_buckets, start_ms, bucket_ms),
            "wifi": self._wifi_bucket_payload(wifi_buckets, start_ms, bucket_ms),
        }

    def _wifi_bucket_payload(
        self, buckets: dict[tuple[int, str], MeanBucket], start_ms: float, bucket_ms: float
    ) -> list[dict[str, Any]]:
        payload = []
        for (index, ssid), bucket in buckets.items():
            item = bucket.as_dict()
            item["ts"] = start_ms + (index + 0.5) * bucket_ms
            item["ssid"] = ssid
            payload.append(item)
        return sorted(payload, key=lambda item: item["ts"])

    def _ping_bucket_payload(
        self,
        buckets: dict[tuple[int, str, str], MeanBucket],
        start_ms: float,
        bucket_ms: float,
    ) -> list[dict[str, Any]]:
        payload = []
        for (index, ssid, target_ip), bucket in buckets.items():
            item = bucket.as_dict()
            item["ts"] = start_ms + (index + 0.5) * bucket_ms
            item["ssid"] = ssid
            item["targetIp"] = target_ip
            payload.append(item)
        return sorted(payload, key=lambda item: item["ts"])

    def _load_wifi(self) -> list[WifiSample]:
        samples: list[WifiSample] = []
        if not self.wifi_csv.exists():
            return samples
        with self.wifi_csv.open(newline="", encoding="utf-8", errors="ignore") as handle:
            for row in csv.DictReader(handle):
                sampled_at = row.get("sampled_at", "")
                ssid = row.get("ssid", "").strip()
                ts = parse_time_ms(sampled_at)
                if ts is None or "\x00" in sampled_at:
                    continue
                samples.append(
                    WifiSample(
                        ts=ts,
                        ssid=ssid,
                        signal_dbm=parse_float(row.get("signal_dbm")),
                        tx_bitrate=parse_bitrate(row.get("tx_bitrate")),
                        rx_bitrate=parse_bitrate(row.get("rx_bitrate")),
                    )
                )
        return samples

    def _load_pings(self) -> list[PingSample]:
        samples: list[PingSample] = []
        if not self.ping_csv.exists():
            return samples
        with self.ping_csv.open(newline="", encoding="utf-8", errors="ignore") as handle:
            for row in csv.DictReader(handle):
                started_at = row.get("ping_started_at", "")
                target_ip = row.get("target_ip", "").strip()
                duration_ms = parse_float(row.get("duration_ms"))
                ts = parse_time_ms(started_at)
                if (
                    ts is None
                    or duration_ms is None
                    or not target_ip
                    or "\x00" in started_at
                    or "\x00" in target_ip
                ):
                    continue
                ssid = self._ssid_for_time(ts)
                if not ssid:
                    continue
                samples.append(
                    PingSample(
                        ts=ts,
                        target_ip=target_ip,
                        duration_ms=duration_ms,
                        ssid=ssid,
                    )
                )
        return samples

    def _ssid_for_time(self, ts: float) -> str:
        index = bisect.bisect_right(self.wifi_times, ts) - 1
        if index < 0:
            return ""
        return self.wifi_samples[index].ssid


def parse_time_ms(value: str) -> float | None:
    try:
        return datetime.fromisoformat(value).timestamp() * 1000
    except (TypeError, ValueError):
        return None


def parse_float(value: str | None) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except ValueError:
        return None


BITRATE_RE = re.compile(r"^\s*([-+]?\d+(?:\.\d+)?)\s*([kmg]?bit/s)", re.I)


def parse_bitrate(value: str | None) -> float | None:
    if not value:
        return None
    match = BITRATE_RE.match(value)
    if not match:
        return None
    amount = float(match.group(1))
    unit = match.group(2).lower()
    if unit.startswith("k"):
        return amount / 1000
    if unit.startswith("g"):
        return amount * 1000
    return amount


def create_app(
    ping_csv: Path = DEFAULT_PING_CSV,
    wifi_csv: Path = DEFAULT_WIFI_CSV,
) -> Flask:
    app = Flask(
        __name__,
        static_folder=str(PACKAGE_ROOT / "static"),
        template_folder=str(PACKAGE_ROOT / "templates"),
    )
    store = TelemetryStore(ping_csv, wifi_csv)

    @app.get("/")
    def index() -> str:
        return render_template("index.html")

    @app.get("/api/meta")
    def meta():
        return jsonify(store.meta())

    @app.get("/api/timeline")
    def timeline():
        start = request.args.get("start", store.start_ms, type=float)
        end = request.args.get("end", store.end_ms, type=float)
        metric = request.args.get("metric", "signal_dbm")
        width = request.args.get("width", 1200, type=int)
        raw_targets = request.args.get("targets")
        targets = (
            {target for target in raw_targets.split(",") if target}
            if raw_targets is not None
            else None
        )
        return jsonify(store.timeline(start, end, metric, width, targets))

    @app.post("/api/reload")
    def reload_data():
        store.reload()
        return jsonify(store.meta())

    return app


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Serve an interactive viewer for ping_track CSV telemetry."
    )
    parser.add_argument(
        "--ping-csv",
        default=DEFAULT_PING_CSV,
        type=Path,
        help="Path to ping_times.csv.",
    )
    parser.add_argument(
        "--wifi-csv",
        default=DEFAULT_WIFI_CSV,
        type=Path,
        help="Path to wifi_stats.csv.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind.")
    parser.add_argument("--port", default=5000, type=int, help="Port to bind.")
    parser.add_argument("--debug", action="store_true", help="Enable Flask debug mode.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    viewer_app = create_app(args.ping_csv, args.wifi_csv)
    viewer_app.run(host=args.host, port=args.port, debug=args.debug)


if __name__ == "__main__":
    main()
