Ping Track
==========

Ping Track records ping latency and Wi-Fi link telemetry to CSV files, then serves
an interactive timeline viewer for debugging network issues.

Install
-------

From this repository:

```bash
python -m pip install .
```

For active development:

```bash
python -m pip install -e .
```

Sample Config file
------------------

```json
{
    "ip_address": [
        "128.2.1.10",
        "10.101.0.48"
    ],
    "timeout_ms": 30000,
    "ping_interval_s": 5,
    "csv_flush_interval_s": 60,
    "csv_file": "data/ping_times.csv",
    "wifi_interface": "",
    "wifi_stats_interval_s": 5,
    "wifi_csv_file": "data/wifi_stats.csv"
}
```

Parameters
----------

Config file fields:

| Field | Type | Default | Description |
| ----- | ---- | ------- | ----------- |
| `ip_address` | list of strings | Required | Hostnames or IP addresses to ping. At least one target is required. |
| `timeout_ms` | integer | `timeout_s * 1000`, or `30000` | Maximum time to wait for each ping response, in milliseconds. |
| `ping_interval_s` | number | `5` | Seconds between ping batches. Each batch sends one ping to every configured target. |
| `csv_flush_interval_s` | number | `60` | Seconds between buffered CSV writes. Rows are also flushed when the collector stops cleanly. |
| `csv_file` | string | `data/ping_times.csv` | Output path for ping timing rows. Relative paths are resolved from the config file directory. |
| `wifi_interface` | string or empty string | Auto-detect | Wi-Fi interface to sample, such as `wlan0` or `wlp0s20f3`. Leave empty to auto-detect from `/proc/net/wireless`. If no interface is found, Wi-Fi sampling is skipped. |
| `wifi_stats_interval_s` | number | `5` | Seconds between Wi-Fi telemetry samples. |
| `wifi_csv_file` | string | `data/wifi_stats.csv` | Output path for Wi-Fi telemetry rows. Relative paths are resolved from the config file directory. |

Collector command options:

| Option | Default | Description |
| ------ | ------- | ----------- |
| `-c, --config PATH` | `config.json` | JSON config file to load. |
| `--headless` | Disabled | Disable the live Rich terminal UI. This is recommended for Docker logs and unattended service runs. |

Viewer command options:

| Option | Default | Description |
| ------ | ------- | ----------- |
| `--ping-csv PATH` | `data/ping_times.csv` | Ping CSV file to read. |
| `--wifi-csv PATH` | `data/wifi_stats.csv` | Wi-Fi CSV file to read. |
| `--host HOST` | `127.0.0.1` | Address for the Flask viewer to bind. Use `0.0.0.0` inside Docker. |
| `--port PORT` | `5000` | Port for the Flask viewer. |
| `--debug` | Disabled | Enable Flask debug mode for local development. |

Collect Telemetry
-----------------

Edit `config.json`, then run:

```bash
ping-track --config config.json
```

The recorder writes ping rows to `data/ping_times.csv` and Wi-Fi rows to
`data/wifi_stats.csv` by default.

View Telemetry
--------------

```bash
ping-track-viewer
```

Then open `http://127.0.0.1:5000`.

To use explicit CSV paths or a different port:

```bash
ping-track-viewer \
  --ping-csv data/ping_times.csv \
  --wifi-csv data/wifi_stats.csv \
  --host 127.0.0.1 \
  --port 5000
```

Linux Notes
-----------

The collector shells out to `ping` and `iw`, and reads interface counters from
`/sys/class/net/<interface>/statistics`. Set `wifi_interface` in `config.json`
if auto-detection does not pick the intended Wi-Fi device.

Docker Compose
--------------

Default headless mode:

```bash
docker compose up --build
```

Compose starts:

- `collector`: runs `ping-track --config /app/config.json --headless`
- `viewer`: serves the timeline at `http://127.0.0.1:5000`

Console collector mode:

The helper script starts the viewer in the background, then runs the collector as
the only attached container so the live console UI gets the best terminal sizing:

```bash
./run-from-docker.sh
```

All-in-one console mode:

```bash
docker compose -f docker-compose.yml -f docker-compose.console.yml up --build
```

This mode runs `ping-track --config /app/config.json` with the live console
output enabled, while redirecting the viewer app logs to `/dev/null`. The viewer
still serves the timeline at `http://127.0.0.1:5000`.

`docker compose up` does not always propagate terminal width to attached service
TTYs. The console override defaults to a 160-column collector display. To set a
specific size:

```bash
COLUMNS=$(tput cols) LINES=$(tput lines) \
  docker compose -f docker-compose.yml -f docker-compose.console.yml up --build
```

The script is equivalent to running the viewer detached and starting the
collector as the only attached container:

```bash
docker compose up --build -d viewer
COLUMNS=$(tput cols) LINES=$(tput lines) \
  docker compose -f docker-compose.yml -f docker-compose.console.yml run --rm collector
```

The config file is mounted from `./config.json` instead of baked into the image.
Both services share the named `ping-track-data` volume at `/app/data`, so the
existing `data/ping_times.csv` and `data/wifi_stats.csv` config paths work from
inside the collector container.

The collector uses host networking plus `NET_RAW` and `NET_ADMIN` so `ping` and
`iw` can inspect the host network stack. If Wi-Fi collection is not needed, leave
`wifi_interface` empty or remove the extra capability/mounts from
`docker-compose.yml`.
