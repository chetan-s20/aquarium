import base64
from datetime import datetime, timedelta, timezone

from app.config import settings
from app.db import SessionLocal
from app.models import Alert, PushDelivery, PushSubscription
from app.services.push import deliver_push_alerts
from conftest import login


def encoded(length):
    return base64.urlsafe_b64encode(b"a" * length).decode().rstrip("=")


def test_push_subscription_and_alert_delivery(client, monkeypatch):
    monkeypatch.setattr(settings, "push_vapid_private_key", "test-private")
    monkeypatch.setattr(settings, "push_vapid_public_key", "test-public")
    endpoint = "https://fcm.googleapis.com/fcm/send/example"
    body = {"endpoint": endpoint, "keys": {"p256dh": encoded(65), "auth": encoded(16)}}
    client.post("/auth/logout")
    assert client.post("/notifications/subscribe", json=body).status_code == 401
    login(client)
    assert client.get("/notifications/config").json()["enabled"] is True
    invalid = {**body, "endpoint": "https://fcm.googleapis.com.evil.invalid/send/example"}
    assert client.post("/notifications/subscribe", json=invalid).status_code == 422
    assert client.post("/notifications/subscribe", json=body).status_code == 200
    assert client.post("/notifications/subscribe", json=body).status_code == 200
    pushes = []
    monkeypatch.setattr("app.api.push.send_push", lambda subscription, payload: pushes.append(payload))
    assert client.post("/notifications/test", json={"endpoint": endpoint}).status_code == 200
    assert pushes[-1]["tag"] == "test"

    with SessionLocal() as db:
        subscription = db.query(PushSubscription).filter_by(endpoint=endpoint).one()
        now = datetime.now(timezone.utc)
        older = Alert(tank_id="tank-a", metric="temperature", severity="warning", reason="old alert",
                      triggered_at=now - timedelta(days=1))
        recent = Alert(tank_id="tank-a", metric="temperature", severity="warning", reason="new alert", triggered_at=now)
        db.add_all([older, recent])
        db.commit()
        old_id, new_id = older.id, recent.id
        try:
            def fail(subscription, payload):
                raise OSError("temporarily offline")
            assert deliver_push_alerts(db, fail)["failed"] >= 1
            assert db.get(PushDelivery, (subscription.id, new_id)) is None
            deliver_push_alerts(db, lambda subscription, payload: pushes.append(payload))
            deliver_push_alerts(db, lambda subscription, payload: pushes.append(payload))
            assert [push["tag"] for push in pushes if push["tag"] == new_id] == [new_id]
            assert not any(push["tag"] == old_id for push in pushes)
        finally:
            assert client.post("/notifications/unsubscribe", json={"endpoint": endpoint}).status_code == 200
            db.query(Alert).filter(Alert.id.in_([old_id, new_id])).delete(synchronize_session=False)
            db.commit()
            client.post("/auth/logout")
