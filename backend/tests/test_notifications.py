from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.db import SessionLocal
from app.models import Alert
from app.services.notifications import deliver_alerts


def test_notification_retry_deduplication_escalation(client, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "alert_escalation_minutes", 2)
    now = datetime.now(timezone.utc)
    events = []
    with SessionLocal() as db:
        alert = Alert(tank_id="tank-a", metric="dissolved_oxygen", severity="critical",
                      status="open", reason="test notification", triggered_at=now)
        db.add(alert)
        db.commit()
        aid = alert.id

        def send(payload, key):
            if payload["alert_id"] == aid:
                events.append(key)

        def failed(payload, key):
            raise OSError("offline")

        try:
            assert deliver_alerts(db, failed, now)["failed"] >= 1
            assert db.get(Alert, aid).notified_at is None
            deliver_alerts(db, send, now)
            deliver_alerts(db, send, now + timedelta(minutes=1))
            deliver_alerts(db, send, now + timedelta(minutes=2))
            deliver_alerts(db, send, now + timedelta(minutes=3))
            assert events == [f"{aid}:initial", f"{aid}:escalation"]
        finally:
            db.delete(db.get(Alert, aid))
            db.commit()


def test_production_rejects_defaults():
    with pytest.raises(ValidationError):
        Settings(app_env="production", simulation_mode=False, device_api_key="dev-device-key-change-me",
                 operator_password="letmein", secret_key="dev-secret-change-me")
    config = Settings(app_env="production", simulation_mode=False, device_api_key="a"*32,
                      operator_password="b"*16, secret_key="c"*40)
    assert config.app_env == "production"
