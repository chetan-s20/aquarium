"""ESP32 on USB serial -> API: reads the FISHUT board's text output and stores it through POST /readings.

    python scripts/serial_bridge.py --port COM5 --tank tank-1
    python scripts/serial_bridge.py --port COM5 --tank tank-1 --ph 7=1.62,4=2.11 --turbidity 0=2.95,100=2.40
    env: API_URL (default http://127.0.0.1:8000), DEVICE_API_KEY

The board prints a block about every 2 s: water temperature (DS18B20), turbidity and pH probe
voltages, and the MPU6050 gyro and accelerometer. Samples are averaged over --every seconds and
stored as one reading per measurement through the MQTT bridge's posting code, so validation,
duplicate checks and alerts stay in the API. While the API is down the current window is retried
until stored; the board's output during that time is not kept.

pH and turbidity probes give volts. Calibrate each with two reference solutions and pass them as
<value>=<volts>. Until then the reading is stored with no value and the volts in raw_value, so the
dashboard shows nothing rather than a made-up number. Each window's volts are logged: read the
calibration volts from there with the probe sitting in each reference solution.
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
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.mqtt_bridge import handle, post_reading  # noqa: E402

log = logging.getLogger("serial_bridge")

# Board label -> key. Other lines (raw ADC counts, MPU chip temperature, relays) are ignored.
FIELDS = {
    "Water Temperature": "temp", "Turbidity Voltage": "turb_v", "pH Voltage": "ph_v",
    "Acceleration X": "ax", "Acceleration Y": "ay", "Acceleration Z": "az",
    "Gyroscope X": "gx", "Gyroscope Y": "gy", "Gyroscope Z": "gz",
}
LINE = re.compile(r"^\s*([A-Za-z ]+?):\s*(-?\d+(?:\.\d+)?)")
# DS18B20 error values: -127 = probe not found, 85 = power-on value before its first conversion.
DS18B20_ERRORS = (-127.0, 85.0)


def two_point(spec: str):
    """'7=1.62,4=2.11' (value=volts at two reference points) -> function from volts to value."""
    (y1, v1), (y2, v2) = (map(float, p.split("=")) for p in spec.split(","))
    if v1 == v2:
        raise ValueError("the two calibration points need different volts")
    # shortcut: straight line through 2 points. Right for pH; a turbidity probe is curved, so add points if a meter disagrees.
    return lambda v: y1 + (y2 - y1) / (v2 - v1) * (v - v1)


class Window:
    """The board's samples over one averaging window."""

    def __init__(self):
        self.samples: dict[str, list[float]] = {}

    def add(self, line: str) -> None:
        m = LINE.match(line)
        key = FIELDS.get(m.group(1)) if m else None
        if not key:
            return
        value = float(m.group(2))
        if key == "temp" and value in DS18B20_ERRORS:
            return
        self.samples.setdefault(key, []).append(value)
        # z is printed last: store this sample's vector size now, so shaking doesn't average out to zero
        k = key[0]
        if key in ("az", "gz") and f"{k}x" in self.samples and f"{k}y" in self.samples:
            size = math.hypot(self.samples[f"{k}x"][-1], self.samples[f"{k}y"][-1], value)
            self.samples.setdefault(f"{k}_size", []).append(size)

    def readings(self, tank: str, at: str, cal: dict) -> list[dict]:
        mean = {k: statistics.fmean(v) for k, v in self.samples.items()}
        out = []

        def add(metric, value, **extra):
            out.append({"sensor_id": f"{tank}-{metric}", "observed_at": at,
                        "value": None if value is None else round(value, 3), **extra})

        if "temp" in mean:
            add("temperature", mean["temp"])
        for metric, key in (("ph", "ph_v"), ("turbidity", "turb_v")):
            if key in mean:
                volts = round(mean[key], 4)
                add(metric, cal[metric](volts) if metric in cal else None, raw_value=volts)
        for metric, k in (("gyro", "g"), ("acceleration", "a")):
            if f"{k}_size" in mean:
                add(metric, mean[f"{k}_size"], raw_payload={a: round(mean[f"{k}{a}"], 3) for a in "xyz"})
        return out


def main() -> None:
    import serial  # pyserial

    ap = argparse.ArgumentParser(description="Store the FISHUT ESP32 board's serial output through the API")
    ap.add_argument("--port", required=True, help="serial port, e.g. COM5 or /dev/ttyUSB0")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--tank", required=True, help="tank id in the dashboard, e.g. tank-1")
    ap.add_argument("--every", type=int, default=60, help="seconds averaged into one stored reading")
    ap.add_argument("--ph", type=two_point, help="pH calibration as pH=volts, e.g. 7=1.62,4=2.11")
    ap.add_argument("--turbidity", type=two_point, help="turbidity calibration as NTU=volts, e.g. 0=2.95,100=2.40")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    api = os.environ.get("API_URL", "http://127.0.0.1:8000").rstrip("/")
    key = os.environ.get("DEVICE_API_KEY", "dev-device-key-change-me")
    cal = {m: f for m, f in (("ph", args.ph), ("turbidity", args.turbidity)) if f}
    for m in ("ph", "turbidity"):
        if m not in cal:
            log.warning("%s is not calibrated: storing volts only (see --%s)", m, m)

    while True:  # reopen the port if the USB cable is pulled or the board resets
        try:
            with serial.Serial(args.port, args.baud, timeout=1) as port:
                log.info("reading %s, storing tank %s to %s every %s s", args.port, args.tank, api, args.every)
                window, end = Window(), time.monotonic() + args.every
                while True:
                    window.add(port.readline().decode(errors="replace"))
                    if time.monotonic() < end:
                        continue
                    readings = window.readings(args.tank, datetime.now(timezone.utc).isoformat(), cal)
                    if readings:
                        log.info(", ".join(
                            f"{r['sensor_id'].removeprefix(args.tank + '-')} {r['value']}"
                            + (f" ({r['raw_value']} V)" if "raw_value" in r else "") for r in readings))
                        handle(json.dumps(readings).encode(), lambda r: post_reading(api, key, r))
                    else:
                        log.warning("no data from the board in the last %s s", args.every)
                    window, end = Window(), time.monotonic() + args.every
        except serial.SerialException as e:
            log.error("serial port problem (%s); retrying in 5 s", e)
            time.sleep(5)


if __name__ == "__main__":
    main()
