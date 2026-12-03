import math

from app.services.calibration import calibrate
from conftest import DEVICE, login


def _raw(client, sensor_id, raw, at):
    r = client.post("/readings", json={"sensor_id": sensor_id, "raw_value": raw, "observed_at": at}, headers=DEVICE)
    assert r.status_code == 201, r.text
    return r.json()


def test_calibration_is_a_line_between_neighbouring_points():
    ph = [{"value": 7.0, "raw": 1.62}, {"value": 4.0, "raw": 2.12}]
    assert calibrate(ph, 1.62) == 7.0 and math.isclose(calibrate(ph, 1.87), 5.5)
    assert math.isclose(calibrate(ph, 1.12), 10.0)  # beyond the buffers: the line continues
    curve = [{"value": 0, "raw": 3.0}, {"value": 100, "raw": 2.0}, {"value": 300, "raw": 1.5}]
    assert math.isclose(calibrate(curve, 2.5), 50) and math.isclose(calibrate(curve, 1.75), 200)


def test_map_a_line_then_calibrate_it_on_the_dashboard(client):
    sid = "tank-a-ph"
    client.cookies.clear()
    assert client.patch(f"/sensors/{sid}", json={"source_label": "pH Voltage", "raw_unit": "V"}).status_code == 401
    login(client)
    assert client.patch(f"/sensors/{sid}", json={"source_label": "pH Voltage", "raw_unit": "V"}).json()["raw_unit"] == "V"

    # volts without a calibration are not a pH
    before = _raw(client, sid, 1.545, "2026-01-03T10:00:00Z")
    assert before["value"] is None and before["quality_status"] == "missing"

    bad = [{"value": 7, "raw": 1.6}]
    assert client.post(f"/sensors/{sid}/calibrations", json={"points": bad}).status_code == 422
    same = [{"value": 7, "raw": 1.6}, {"value": 4, "raw": 1.6}]
    assert client.post(f"/sensors/{sid}/calibrations", json={"points": same}).status_code == 422
    points = [{"value": 7.0, "raw": 1.62}, {"value": 4.0, "raw": 2.12}]
    cal = client.post(f"/sensors/{sid}/calibrations", json={"points": points, "notes": "pH 4 and 7 buffers"})
    assert cal.status_code == 201 and cal.json()["performed_by"] == "operator"

    after = _raw(client, sid, 1.545, "2026-01-03T10:05:00Z")  # applies at once, no bridge restart
    assert math.isclose(after["value"], 7.45) and after["quality_status"] == "valid"
    sensor = next(s for s in client.get("/tanks/tank-a/sensors").json() if s["id"] == sid)
    assert sensor["calibration"]["points"] == points and sensor["source_label"] == "pH Voltage"
    assert len(client.get(f"/sensors/{sid}/calibrations").json()) == 1


def test_a_board_line_feeds_one_sensor_and_unit_lines_pass_through(client):
    login(client)
    client.patch("/sensors/tank-a-temperature", json={"source_label": "Water Temperature", "raw_unit": None})
    assert _raw(client, "tank-a-temperature", 27.5, "2026-01-03T11:00:00Z")["value"] == 27.5  # already in degC
    client.patch("/sensors/tank-a-turbidity", json={"source_label": "Water Temperature"})
    labels = {s["id"]: s["source_label"] for s in client.get("/tanks/tank-a/sensors").json()}
    assert labels["tank-a-turbidity"] == "Water Temperature" and labels["tank-a-temperature"] is None
    client.patch("/sensors/tank-a-turbidity", json={"source_label": None})


def test_new_probe_and_board_lines(client):
    login(client)
    assert client.post("/tanks/tank-a/sensors", json={"metric": "ph"}).status_code == 409  # already there
    assert client.post("/tanks/tank-a/sensors", json={"metric": "salinity"}).status_code == 422
    lines = {"lines": {"pH Voltage": 0.15, "Dissolved Oxygen": 6.2}}
    assert client.put("/devices/tank-a-water/board-lines", json=lines).status_code == 401  # devices only
    assert client.put("/devices/tank-a-water/board-lines", json=lines, headers=DEVICE).json() == {"stored": 2}
    [board] = client.get("/tanks/tank-a/board-lines").json()
    assert board["device_id"] == "tank-a-water" and board["lines"]["Dissolved Oxygen"] == 6.2
