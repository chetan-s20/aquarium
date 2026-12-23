from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.auth import require_user
from app.db import get_db
from app.models import Reading, Sensor, Tank, Threshold, User
from app.schemas import SensorStatus, TankCreate, TankDimensions, TankRead, ThresholdRead
from app.services.audit import audit
from app.services.calibration import latest_calibration
from app.services.forecast import dawn_do_forecast, next_dawn

router = APIRouter(prefix="/tanks", tags=["tanks"])


def _tank(db: Session, tank_id: str) -> Tank:
    tank = db.get(Tank, tank_id)
    if not tank:
        raise HTTPException(status_code=404, detail="tank not found")
    return tank


@router.get("", response_model=list[TankRead])
def list_tanks(db: Session = Depends(get_db)):
    return db.query(Tank).order_by(Tank.created_at).all()


@router.post("", response_model=TankRead, status_code=201)
def create_tank(payload: TankCreate, db: Session = Depends(get_db), user: User = Depends(require_user)):
    tank = Tank(**payload.model_dump())
    db.add(tank)
    db.flush()
    audit(db, user.name, "create_tank", "tank", tank.id, payload.name)
    db.commit()
    db.refresh(tank)
    return tank


@router.get("/{tank_id}", response_model=TankRead)
def get_tank(tank_id: str, db: Session = Depends(get_db)):
    return _tank(db, tank_id)


@router.patch("/{tank_id}/dimensions", response_model=TankRead)
def update_dimensions(tank_id: str, payload: TankDimensions, db: Session = Depends(get_db),
                      user: User = Depends(require_user)):
    tank = _tank(db, tank_id)
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(tank, key, value)
    audit(db, user.name, "update_dimensions", "tank", tank.id)
    db.commit()
    db.refresh(tank)
    return tank


@router.get("/{tank_id}/sensors", response_model=list[SensorStatus])
def list_sensors(tank_id: str, db: Session = Depends(get_db)):
    """Every sensor with its newest reading, raw volts included: the live sensor check polls this."""
    _tank(db, tank_id)
    sensors = db.query(Sensor).filter(Sensor.tank_id == tank_id).order_by(Sensor.metric).all()
    for s in sensors:
        s.latest = db.query(Reading).filter(Reading.sensor_id == s.id).order_by(Reading.observed_at.desc()).first()
        s.calibration = latest_calibration(db, s.id)
    return sensors


@router.get("/{tank_id}/thresholds", response_model=list[ThresholdRead])
def list_thresholds(tank_id: str, db: Session = Depends(get_db)):
    """Effective limits per metric: tank-specific rows override global (tank_id NULL) ones."""
    _tank(db, tank_id)
    rows = db.query(Threshold).filter((Threshold.tank_id == tank_id) | (Threshold.tank_id.is_(None))).all()
    effective: dict[str, Threshold] = {}
    for t in sorted(rows, key=lambda t: t.tank_id is not None):
        effective[t.metric] = t
    return list(effective.values())


@router.get("/{tank_id}/forecast")
def dawn_forecast(tank_id: str, db: Session = Depends(get_db)):
    """Tonight's pre-dawn oxygen forecast; null without a day of readings. Not yet validated on real nights."""
    _tank(db, tank_id)
    now = datetime.now(timezone.utc)
    f = dawn_do_forecast(db, tank_id, now)
    return {"dawn_at": next_dawn(now), "dissolved_oxygen": None if f is None else round(f, 2)}
