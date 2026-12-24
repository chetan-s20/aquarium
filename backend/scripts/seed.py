"""Create the operator account, thresholds, tanks, devices and sensors.

SIMULATION_MODE=true: two demo tanks and a week of SIMULATED readings and fish positions.
SIMULATION_MODE=false (default): only the real set-up in REAL_TANKS, no readings.

Run after `alembic upgrade head`:  python scripts/seed.py [--hours 168]
Safe to re-run: existing rows are kept and demo readings are only topped up to now.
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy.orm import Session  # noqa: E402

from app.auth import hash_password
from app.catalog import METRICS  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Device, Sensor, Tank, Threshold, User  # noqa: E402
from app.services.fish_simulator import simulate_fish  # noqa: E402
from app.services.simulator import run_simulation  # noqa: E402

TANKS = [
    # Species are placeholders until the farm confirms stocking.
    # Camera tracking of individual fish needs clear water and a camera that sees the whole tank,
    # so the demo uses indoor tanks. length/depth = the area the side camera sees.
    dict(id="tank-a", name="Tank A", species="Rohu fingerlings (provisional)", life_stage="nursery",
         volume_liters=600, location="Hatchery shed", length_cm=150, depth_cm=60),
    dict(id="tank-b", name="Tank B", species="Catla fingerlings (provisional)", life_stage="nursery",
         volume_liters=450, location="Hatchery shed", length_cm=120, depth_cm=55),
]

# The real set-up (3 Dec 2026): one tank, an ESP32 board on USB (scripts/serial_bridge.py) and a USB
# camera (ml/fish_activity.py, ml/track_fish.py). Fill in species and the camera's view size once known.
REAL_TANKS = [dict(id="tank-1", name="Tank 1")]
# The current firmware has all water probe channels. Uncalibrated analog
# measurements are stored as volts with a missing calibrated measurement.
NOT_FITTED = set()
# Which line of the ESP32's output feeds each sensor when it is first registered, and "V" for probe
# volts that need a calibration. After that, the dashboard's Sensor setup owns the mapping.
BOARD_LINES = {"temperature": ("Water Temperature", None), "ph": ("pH Voltage", "V"),
               "turbidity": ("Turbidity Voltage", "V"), "dissolved_oxygen": ("DO Voltage", "V")}

# How far a value must recover past the warning limit before an alert closes (stops flapping).
HYSTERESIS = {"dissolved_oxygen": 0.3, "temperature": 0.5, "ph": 0.1, "turbidity": 5.0}


def seed(db: Session, hours: int = 168, fish_hours: int = 48, *, tank_id: str = "tank-1") -> int:
    if not db.query(User).filter_by(name="operator").first():
        db.add(User(name="operator",
                    password_hash=hash_password(settings.operator_password, salt="operator"),
                    role="operator"))
        db.commit()
    for metric, spec in METRICS.items():
        if spec["thresholds"] and not db.query(Threshold).filter_by(metric=metric, tank_id=None).first():
            lc, lw, hw, hc = spec["thresholds"]
            db.add(Threshold(
                metric=metric, low_critical=lc, low_warning=lw, high_warning=hw, high_critical=hc,
                hysteresis=HYSTERESIS[metric],
                source="provisional - confirm per species", reference=spec["reference"],
            ))
    demo = settings.simulation_mode
    status = "simulated" if demo else "active"
    real_tanks = REAL_TANKS if tank_id == "tank-1" else [dict(id=tank_id, name=tank_id)]
    for t in TANKS if demo else real_tanks:
        if not db.get(Tank, t["id"]):
            db.add(Tank(**t))
            db.flush()  # PostgreSQL enforces foreign keys: the tank row must exist before its devices
        for kind, dtype in (("water", "water_probe"), ("camera", "camera")):
            did = f"{t['id']}-{kind}"
            if not db.get(Device, did):
                db.add(Device(id=did, tank_id=t["id"], name=f"{t['name']} {kind}", device_type=dtype, status=status))
        db.flush()  # devices before the sensors that reference them
        for metric, spec in METRICS.items():
            sid = f"{t['id']}-{metric}"
            if not demo and metric in NOT_FITTED:
                continue
            if not db.get(Sensor, sid):
                label, raw_unit = (None, None) if demo else BOARD_LINES.get(metric, (None, None))
                db.add(Sensor(
                    id=sid, device_id=f"{t['id']}-{spec['source']}", tank_id=t["id"], metric=metric,
                    source_label=label, raw_unit=raw_unit,
                    unit=spec["unit"], physical_min=spec["physical"][0], physical_max=spec["physical"][1],
                    sampling_interval_seconds=600 if demo else 60, status=status,
                ))
    db.commit()
    if not demo:
        return 0
    n = sum(run_simulation(db, t["id"], hours=hours, seed=i) for i, t in enumerate(TANKS))
    for i, t in enumerate(TANKS):
        simulate_fish(db, t["id"], hours=fish_hours, seed=i)
    return n


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--hours", type=int, default=168)
    ap.add_argument("--tank", default="tank-1", help="Tank ID to register in live mode")
    args = ap.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,19}", args.tank):
        ap.error("--tank must contain 1 to 19 letters, digits, underscores or hyphens")
    with SessionLocal() as session:
        n = seed(session, args.hours, tank_id=args.tank)
    if settings.simulation_mode:
        print(f"Seeded demo tanks; inserted {n} SIMULATED readings and 48 h of SIMULATED fish positions.")
    else:
        print(f"Registered {args.tank} (SIMULATION_MODE=false: no demo data).")
