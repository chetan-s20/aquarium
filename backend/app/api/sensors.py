"""Sensor setup: which board line feeds each sensor, and probe calibrations (dashboard, operator login).

The serial bridge reports every "Label: number" line the board prints (PUT board-lines) and sends
mapped lines as raw values; POST /readings turns them into measurements with the latest calibration.
"""
import math
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Security
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.auth import require_user
from app.catalog import METRICS
from app.db import get_db
from app.models import Calibration, Device, Sensor, Tank, User
from app.schemas import CalibrationRead, SensorRead
from app.security import require_device_key
from app.services.audit import audit

router = APIRouter(tags=["sensor setup"])


class SensorMap(BaseModel):
    source_label: Optional[str] = Field(default=None, max_length=120, description='board line, e.g. "pH Voltage"; null = none')
    raw_unit: Optional[str] = Field(default=None, max_length=20, description='"V" when the line is probe volts needing calibration')


class SensorAdd(SensorMap):
    metric: str


class Point(BaseModel):
    value: float = Field(description="the reference, e.g. 7.0 for pH 7 buffer")
    raw: float = Field(description="what the probe read in it, e.g. 1.62 (V)")

    @field_validator("value", "raw")
    @classmethod
    def _finite(cls, v: float) -> float:
        if not math.isfinite(v):
            raise ValueError("must be a number")
        return v


class CalibrationIn(BaseModel):
    points: list[Point] = Field(min_length=2, max_length=10)
    method: str = Field(default="reference solutions", max_length=60)
    notes: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("points")
    @classmethod
    def _distinct(cls, pts: list[Point]) -> list[Point]:
        if len({p.raw for p in pts}) != len(pts):
            raise ValueError("each point needs a different probe reading")
        return pts


class BoardLines(BaseModel):
    lines: dict[str, float] = Field(max_length=100)


def _sensor(db: Session, sensor_id: str) -> Sensor:
    sensor = db.get(Sensor, sensor_id)
    if not sensor:
        raise HTTPException(status_code=404, detail="sensor not found")
    return sensor


def _free_label(db: Session, sensor: Sensor) -> None:
    """One board line feeds one sensor: take the label off any other sensor of the same board."""
    if sensor.source_label:
        for other in db.query(Sensor).filter(Sensor.device_id == sensor.device_id, Sensor.id != sensor.id,
                                             Sensor.source_label == sensor.source_label):
            other.source_label = None


@router.patch("/sensors/{sensor_id}", response_model=SensorRead)
def map_sensor(sensor_id: str, body: SensorMap, db: Session = Depends(get_db), user: User = Depends(require_user)):
    sensor = _sensor(db, sensor_id)
    for field in body.model_fields_set:
        setattr(sensor, field, getattr(body, field))
    _free_label(db, sensor)
    audit(db, user.name, "map_sensor", "sensor", sensor.id, f"{sensor.source_label} ({sensor.raw_unit or sensor.unit})")
    db.commit()
    return sensor


@router.post("/tanks/{tank_id}/sensors", response_model=SensorRead, status_code=201)
def add_sensor(tank_id: str, body: SensorAdd, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Register a newly fitted probe (e.g. dissolved oxygen) on the tank's board."""
    if not db.get(Tank, tank_id):
        raise HTTPException(status_code=404, detail="tank not found")
    spec = METRICS.get(body.metric)
    if spec is None:
        raise HTTPException(status_code=422, detail=f"unknown measurement: {body.metric}")
    sid, device_id = f"{tank_id}-{body.metric}", f"{tank_id}-{spec['source']}"
    if db.get(Sensor, sid):
        raise HTTPException(status_code=409, detail="this tank already has that sensor")
    if not db.get(Device, device_id):
        raise HTTPException(status_code=404, detail=f"device {device_id} not found")
    sensor = Sensor(id=sid, device_id=device_id, tank_id=tank_id, metric=body.metric, unit=spec["unit"],
                    physical_min=spec["physical"][0], physical_max=spec["physical"][1], sampling_interval_seconds=60,
                    status="active", source_label=body.source_label, raw_unit=body.raw_unit)
    db.add(sensor)
    db.flush()
    _free_label(db, sensor)
    audit(db, user.name, "add_sensor", "sensor", sid, body.source_label)
    db.commit()
    return sensor


@router.post("/sensors/{sensor_id}/calibrations", response_model=CalibrationRead, status_code=201)
def add_calibration(sensor_id: str, body: CalibrationIn, db: Session = Depends(get_db), user: User = Depends(require_user)):
    sensor = _sensor(db, sensor_id)
    points = [p.model_dump() for p in body.points]
    cal = Calibration(sensor_id=sensor.id, calibrated_at=datetime.now(timezone.utc), method=body.method,
                      reference=f"{len(points)} points", points=points, performed_by=user.name, notes=body.notes)
    db.add(cal)
    db.flush()
    audit(db, user.name, "calibrate", "sensor", sensor.id, ", ".join(f"{p['value']:g} at {p['raw']:g}" for p in points))
    db.commit()
    return cal


@router.get("/sensors/{sensor_id}/calibrations", response_model=list[CalibrationRead])
def list_calibrations(sensor_id: str, db: Session = Depends(get_db)):
    _sensor(db, sensor_id)
    return (db.query(Calibration).filter(Calibration.sensor_id == sensor_id, Calibration.points.isnot(None))
            .order_by(Calibration.calibrated_at.desc()).all())


@router.put("/devices/{device_id}/board-lines")
def report_board_lines(device_id: str, body: BoardLines, db: Session = Depends(get_db), _key: str = Security(require_device_key)):
    device = db.get(Device, device_id)
    if not device:
        raise HTTPException(status_code=404, detail="device not found")
    device.board_lines = body.lines
    device.updated_at = datetime.now(timezone.utc)
    db.commit()
    return {"stored": len(body.lines)}


@router.get("/tanks/{tank_id}/board-lines")
def board_lines(tank_id: str, db: Session = Depends(get_db)):
    """The lines each board of the tank printed last, for mapping them to sensors."""
    return [{"device_id": d.id, "device_name": d.name, "lines": d.board_lines,
             "updated_at": d.updated_at.replace(tzinfo=timezone.utc) if d.updated_at.tzinfo is None else d.updated_at}
            for d in db.query(Device).filter(Device.tank_id == tank_id, Device.board_lines.isnot(None)).order_by(Device.id)]
