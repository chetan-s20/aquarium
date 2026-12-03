"""Probe calibration: reference points turn the volts a probe reads into its measurement.

Each point is {"value": reference, "raw": what the probe read in it}, e.g. pH 7.0 at 1.62 V.
Between two neighbouring points the reading follows a straight line; outside the measured range the
nearest end segment is extended. Two points suit pH (its probe is linear); a curved probe such as
turbidity gets more points.
"""
from typing import Optional

from sqlalchemy.orm import Session

from app.models import Calibration


def calibrate(points: list[dict], raw: float) -> float:
    pts = sorted((p["raw"], p["value"]) for p in points)
    i = next((k for k in range(1, len(pts) - 1) if raw < pts[k][0]), len(pts) - 1)
    (r0, v0), (r1, v1) = pts[i - 1], pts[i]
    return v0 + (v1 - v0) * (raw - r0) / (r1 - r0)


def latest_calibration(db: Session, sensor_id: str) -> Optional[Calibration]:
    return (db.query(Calibration)
            .filter(Calibration.sensor_id == sensor_id, Calibration.points.isnot(None))
            .order_by(Calibration.calibrated_at.desc())
            .first())
