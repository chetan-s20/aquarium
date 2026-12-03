import math
from datetime import datetime, timezone

from app.config import settings
from app.db import SessionLocal
from scripts.seed import seed
from scripts.serial_bridge import Window, two_point

from conftest import DEVICE

# One block as the FISHUT ESP32 prints it (captured from the board on COM5, 3 Dec 2026).
BLOCK = """========== FISHUT LIVE DATA ==========
WATER TEMPERATURE
Water Temperature: {t} ��C
TURBIDITY SENSOR
Turbidity Raw: 2347
Turbidity Voltage: 2.011 V
pH SENSOR
pH Raw: 112
pH Voltage: {ph} V
MPU6050 MOTION DATA
-- ACCELEROMETER --
Acceleration X: -5.914 m/s2
Acceleration Y: -6.215 m/s2
Acceleration Z: -5.061 m/s2
-- GYROSCOPE --
Gyroscope X: -1.06 deg/s
Gyroscope Y: 2.21 deg/s
Gyroscope Z: 0.21 deg/s
-- MPU TEMPERATURE --
MPU Temperature: 40.91 ��C
RELAY STATUS
Relay 1: OFF
======================================
"""


def feed(*blocks: str) -> Window:
    w = Window()
    for b in blocks:
        for line in b.splitlines():
            w.add(line)
    return w


def by_sensor(readings):
    return {r["sensor_id"]: r for r in readings}


def test_window_averages_and_skips_probe_errors():
    w = feed(BLOCK.format(t=21.0, ph=0.2), BLOCK.format(t=-127.00, ph=0.4), BLOCK.format(t=22.0, ph=0.3))
    r = by_sensor(w.readings("tank-1", "2026-12-03T00:00:00+00:00", {}))
    # MPU chip temperature, raw ADC counts and relays are not stored
    assert set(r) == {f"tank-1-{m}" for m in ("temperature", "ph", "turbidity", "gyro", "acceleration")}
    assert r["tank-1-temperature"]["value"] == 21.5  # -127 means "probe not found", not a temperature
    assert r["tank-1-ph"]["value"] is None and r["tank-1-ph"]["raw_value"] == 0.3  # not calibrated: volts only
    assert r["tank-1-gyro"]["value"] == round(math.hypot(-1.06, 2.21, 0.21), 3)
    assert r["tank-1-acceleration"]["raw_payload"] == {"x": -5.914, "y": -6.215, "z": -5.061}


def test_two_point_calibration():
    ph = two_point("7=1.62,4=2.12")
    assert ph(1.62) == 7 and math.isclose(ph(2.12), 4) and math.isclose(ph(1.87), 5.5)
    r = by_sensor(feed(BLOCK.format(t=21, ph=1.87)).readings("tank-1", "t", {"ph": ph}))
    assert r["tank-1-ph"]["value"] == 5.5 and r["tank-1-ph"]["raw_value"] == 1.87


def test_empty_window_stores_nothing():
    assert Window().readings("tank-1", "t", {}) == []


def test_real_tank_takes_the_boards_readings(client, monkeypatch):
    monkeypatch.setattr(settings, "simulation_mode", False)
    with SessionLocal() as db:
        assert seed(db) == 0  # registers tank-1, writes no demo data
    sensors = {s["metric"] for s in client.get("/tanks/tank-1/sensors").json()}
    assert {"temperature", "ph", "turbidity", "gyro", "acceleration", "fish_activity"} <= sensors
    assert "dissolved_oxygen" not in sensors  # not fitted yet

    at = datetime.now(timezone.utc).isoformat()
    for reading in feed(BLOCK.format(t=21.1, ph=0.2)).readings("tank-1", at, {}):
        assert client.post("/readings", json=reading, headers=DEVICE).status_code == 201
    stored = {r["metric"]: r for r in client.get("/readings", params={"tank_id": "tank-1"}).json()}
    assert stored["temperature"]["quality_status"] == "valid" and stored["temperature"]["source"] == "sensor"
    assert stored["ph"]["quality_status"] == "missing" and stored["ph"]["raw_value"] == 0.2  # volts kept

    live = {s["metric"]: s["latest"] for s in client.get("/tanks/tank-1/sensors").json()}
    assert live["ph"]["raw_value"] == 0.2 and live["temperature"]["value"] == 21.1
    assert live["fish_activity"] is None  # registered, nothing received yet
