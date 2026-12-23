import math
from datetime import datetime, timezone

from app.config import settings
from app.db import SessionLocal
from scripts.seed import seed
from scripts.serial_bridge import Window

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
BOOT = "rst:0x1 (POWERON_RESET),boot:0x17 (SPI_FAST_FLASH_BOOT)\nload:0x3fff0030,len:4876\nconfigsip: 0, SPIWP:0xee\n"
MAPPING = {"Water Temperature": "tank-1-temperature", "pH Voltage": "tank-1-ph", "Turbidity Voltage": "tank-1-turbidity"}


def test_dissolved_oxygen_voltage_remains_raw_until_calibrated():
    window = Window()
    window.add("DO Raw: 1450")
    window.add("DO Voltage: 1.1250 V")
    window.add("DO mg/L: Pending sensor calibration")
    readings = window.readings("tank-1", "2026-12-03T00:00:00+00:00",
                               {"DO Voltage": "tank-1-dissolved_oxygen"})
    assert readings == [{"sensor_id": "tank-1-dissolved_oxygen",
                         "observed_at": "2026-12-03T00:00:00+00:00",
                         "raw_value": 1.125}]


def feed(*blocks: str) -> Window:
    w = Window()
    for b in blocks:
        for line in b.splitlines():
            w.add(line)
    return w


def by_sensor(readings):
    return {r["sensor_id"]: r for r in readings}


def test_window_reports_every_board_line_and_skips_errors_and_boot_lines():
    w = feed(BOOT, BLOCK.format(t=21.0, ph=0.2), BLOCK.format(t=-127.00, ph=0.4), BLOCK.format(t=22.0, ph=0.3))
    lines = w.lines()
    # the sensor box's axes are combined by the bridge itself, not offered for mapping
    assert set(lines) == {"Water Temperature", "Turbidity Raw", "Turbidity Voltage", "pH Raw", "pH Voltage", "MPU Temperature"}
    assert lines["Water Temperature"] == 21.5  # -127 means "probe not found", not a temperature
    assert lines["pH Voltage"] == 0.3


def test_mapped_lines_go_out_raw_and_the_box_is_computed():
    r = by_sensor(feed(BLOCK.format(t=21.0, ph=0.2)).readings("tank-1", "2026-12-03T00:00:00+00:00", MAPPING))
    assert set(r) == {"tank-1-temperature", "tank-1-ph", "tank-1-turbidity", "tank-1-gyro", "tank-1-acceleration"}
    assert r["tank-1-ph"]["raw_value"] == 0.2 and "value" not in r["tank-1-ph"]  # the server calibrates
    assert r["tank-1-temperature"]["raw_value"] == 21.0
    assert r["tank-1-gyro"]["value"] == round(math.hypot(-1.06, 2.21, 0.21), 3)
    assert r["tank-1-acceleration"]["raw_payload"] == {"x": -5.914, "y": -6.215, "z": -5.061}
    # unmapped lines are not sent as readings
    assert "tank-1-turbidity" not in by_sensor(feed(BLOCK.format(t=21, ph=0.2)).readings("tank-1", "t", {"pH Voltage": "tank-1-ph"}))


def test_empty_window_stores_nothing():
    assert Window().readings("tank-1", "t", MAPPING) == [] and Window().lines() == {}


def test_real_tank_takes_the_boards_readings(client, monkeypatch):
    monkeypatch.setattr(settings, "simulation_mode", False)
    with SessionLocal() as db:
        assert seed(db) == 0  # registers tank-1, writes no demo data
    sensors = client.get("/tanks/tank-1/sensors").json()
    metrics = {s["metric"] for s in sensors}
    assert {"temperature", "ph", "turbidity", "gyro", "acceleration", "fish_activity"} <= metrics
    assert "dissolved_oxygen" in metrics
    mapping = {s["source_label"]: s["id"] for s in sensors if s["source_label"]}  # what the bridge reads
    assert mapping == {**MAPPING, "DO Voltage": "tank-1-dissolved_oxygen"}

    at = datetime.now(timezone.utc).isoformat()
    for reading in feed(BLOCK.format(t=21.1, ph=0.2)).readings("tank-1", at, mapping):
        assert client.post("/readings", json=reading, headers=DEVICE).status_code == 201
    stored = {r["metric"]: r for r in client.get("/readings", params={"tank_id": "tank-1"}).json()}
    assert stored["temperature"]["value"] == 21.1 and stored["temperature"]["quality_status"] == "valid"
    assert stored["ph"]["quality_status"] == "missing" and stored["ph"]["raw_value"] == 0.2  # volts, not calibrated

    live = {s["metric"]: s["latest"] for s in client.get("/tanks/tank-1/sensors").json()}
    assert live["ph"]["raw_value"] == 0.2 and live["temperature"]["value"] == 21.1
    assert live["fish_activity"] is None  # registered, nothing received yet
