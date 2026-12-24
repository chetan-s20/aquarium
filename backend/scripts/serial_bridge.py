"""ESP32 on USB serial -> API: reads the FISHUT board's text output and stores it through POST /readings.

    python scripts/serial_bridge.py --port COM5 --tank tank-1
    env: API_URL (default http://127.0.0.1:8000), DEVICE_API_KEY

The board prints a block about every 2 s of "Label: number" lines (water temperature, turbidity and
pH probe voltages, MPU6050 gyro and accelerometer, ...). Every --every seconds the bridge:

1. reads which line feeds which sensor from the dashboard's Sensor setup (GET /tanks/<tank>/sensors),
2. sends each mapped line's average as a raw value; the server turns it into the measurement, with
   the sensor's latest calibration for probe volts (pH, turbidity), so calibrating needs no restart,
3. sends the sensor box's turn rate and acceleration, computed here from the three axis lines,
4. reports every line it saw (PUT /devices/<device>/board-lines), so the Sensor setup can list them.

Posting goes through the MQTT bridge's code: it retries while the API is down (the current window is
kept until stored; the board's output during that time is not). DS18B20 error values (-127, 85) are
dropped, and the port is reopened if the USB cable is pulled.
"""
import argparse
import json
import logging
import math
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.mqtt_bridge import handle, post_reading  # noqa: E402

log = logging.getLogger("serial_bridge")

# "Label: number", the number ending the line or followed by its unit; not boot lines like "rst:0x1".
LINE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9 ]*?):\s*(-?\d+(?:\.\d+)?)(?=\s|$)")
# The sensor box (MPU6050): the bridge itself turns each 3-axis sample into one size, so shaking
# doesn't average out to zero. These lines are not offered for mapping.
AXES = {"Acceleration X": "ax", "Acceleration Y": "ay", "Acceleration Z": "az",
        "Gyroscope X": "gx", "Gyroscope Y": "gy", "Gyroscope Z": "gz"}
# DS18B20 error values: -127 = probe not found, 85 = power-on value before its first conversion.
DS18B20_ERRORS = (-127.0, 85.0)


class Window:
    """The board's samples over one averaging window."""

    def __init__(self):
        self.samples: dict[str, list[float]] = {}  # board label -> values
        self.axes: dict[str, list[float]] = {}

    def add(self, line: str) -> None:
        m = LINE.match(line)
        if not m:
            return
        label, value = m.group(1).strip(), float(m.group(2))
        key = AXES.get(label)
        if key is None:
            if "temperature" in label.lower() and value in DS18B20_ERRORS:
                return
            self.samples.setdefault(label, []).append(value)
            return
        self.axes.setdefault(key, []).append(value)
        k = key[0]  # "a" or "g"; z is printed last: size of this sample's vector
        if key[1] == "z" and self.axes.get(f"{k}x") and self.axes.get(f"{k}y"):
            size = math.hypot(self.axes[f"{k}x"][-1], self.axes[f"{k}y"][-1], value)
            self.axes.setdefault(f"{k}_size", []).append(size)

    def lines(self) -> dict[str, float]:
        """Every board line's average: what the Sensor setup offers for mapping."""
        return {label: round(statistics.fmean(v), 4) for label, v in self.samples.items()}

    def readings(self, tank: str, at: str, mapping: dict[str, str]) -> list[dict]:
        """mapping: board label -> sensor id. Mapped lines go out raw; the server makes the measurement."""
        lines = self.lines()
        out = [{"sensor_id": sid, "observed_at": at, "raw_value": lines[label]}
               for label, sid in mapping.items() if label in lines]
        mean = {k: statistics.fmean(v) for k, v in self.axes.items()}
        for metric, k in (("gyro", "g"), ("acceleration", "a")):
            if f"{k}_size" in mean:
                out.append({"sensor_id": f"{tank}-{metric}", "observed_at": at, "value": round(mean[f"{k}_size"], 3),
                            "raw_payload": {a: round(mean[f"{k}{a}"], 3) for a in "xyz"}})
        return out


def main() -> None:
    import serial  # pyserial

    ap = argparse.ArgumentParser(description="Store the FISHUT ESP32 board's serial output through the API")
    ap.add_argument("--port", required=True, help="serial port, e.g. COM5 or /dev/ttyUSB0")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--tank", required=True, help="tank id in the dashboard, e.g. tank-1")
    ap.add_argument("--device", help="the board's device id (default: <tank>-water)")
    ap.add_argument("--every", type=int, default=60, help="seconds averaged into one stored reading")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    api = os.environ.get("API_URL", "http://127.0.0.1:8000").rstrip("/")
    key = os.environ.get("DEVICE_API_KEY", "dev-device-key-change-me")
    device = args.device or f"{args.tank}-water"
    mapping: dict[str, str] = {}

    def refresh_mapping() -> None:
        nonlocal mapping
        try:
            with urllib.request.urlopen(f"{api}/tanks/{args.tank}/sensors", timeout=10) as r:
                new = {s["source_label"]: s["id"] for s in json.load(r) if s.get("source_label")}
        except (OSError, ValueError) as e:
            log.warning("could not read the Sensor setup (%s); keeping the last mapping", e)
            return
        if new != mapping:
            log.info("board lines mapped: %s", ", ".join(f"{k} -> {v}" for k, v in new.items()) or "none")
        mapping = new

    def report_lines(lines: dict[str, float]) -> None:
        req = urllib.request.Request(f"{api}/devices/{device}/board-lines", data=json.dumps({"lines": lines}).encode(),
                                     method="PUT", headers={"Content-Type": "application/json", "X-Device-Key": key})
        try:
            urllib.request.urlopen(req, timeout=10).close()
        except (OSError, ValueError) as e:  # only the Sensor setup's list goes stale; readings are unaffected
            log.warning("could not report the board's lines (%s)", e)

    while True:  # reopen the port if the USB cable is pulled or the board resets
        try:
            with serial.Serial(args.port, args.baud, timeout=1) as port:
                log.info("reading %s, storing tank %s to %s every %s s", args.port, args.tank, api, args.every)
                window, end = Window(), time.monotonic() + args.every
                received_bytes = 0
                while True:
                    raw = port.readline()
                    received_bytes += len(raw)
                    window.add(raw.decode(errors="replace"))
                    if time.monotonic() < end:
                        continue
                    refresh_mapping()
                    readings = window.readings(args.tank, datetime.now(timezone.utc).isoformat(), mapping)
                    if readings:
                        log.info(", ".join(f"{r['sensor_id'].removeprefix(args.tank + '-')} "
                                           f"{r.get('value', r.get('raw_value'))}" for r in readings))
                        handle(json.dumps(readings).encode(), lambda r: post_reading(api, key, r))
                    lines = window.lines()
                    if lines:
                        report_lines(lines)
                    if not readings:
                        if lines:
                            log.warning("received board fields with no mapped readings: %s", ", ".join(sorted(lines)))
                        elif received_bytes:
                            log.warning("received %s bytes with no usable sensor readings; check firmware output at %s baud",
                                        received_bytes, args.baud)
                        else:
                            log.warning("received no serial bytes from %s in the last %s s", args.port, args.every)
                    window, end = Window(), time.monotonic() + args.every
                    received_bytes = 0
        except serial.SerialException as e:
            log.error("serial port problem (%s); retrying in 5 s", e)
            time.sleep(5)


if __name__ == "__main__":
    main()
