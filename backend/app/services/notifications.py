"""Provider-neutral delivery for critical alerts, using a configured webhook."""
import json
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen

from sqlalchemy.orm import Session

from app.config import settings
from app.models import Alert
from app.services.fish import as_utc


def send_webhook(payload: dict, event_id: str) -> None:
    headers = {"Content-Type": "application/json", "Idempotency-Key": event_id}
    if settings.alert_webhook_token:
        headers["Authorization"] = f"Bearer {settings.alert_webhook_token}"
    req = Request(settings.alert_webhook_url, json.dumps(payload).encode(),
                  headers=headers, method="POST")
    with urlopen(req, timeout=10) as response:
        if not 200 <= response.status < 300:
            raise OSError(f"Webhook returned HTTP {response.status}")


def deliver_alerts(db: Session, send=send_webhook, now=None) -> dict:
    """One initial delivery and one escalation for unacknowledged critical alerts.

    Run a single worker. A stable event id allows the receiver to deduplicate
    retries if it receives a request just before the database commit fails.
    """
    now = now or datetime.now(timezone.utc)
    sent = failed = 0
    alerts = db.query(Alert).filter(
        Alert.severity == "critical", Alert.status == "open",
        Alert.resolved_at.is_(None), Alert.acknowledged_at.is_(None)
    ).order_by(Alert.triggered_at).all()
    for alert in alerts:
        if alert.notified_at is None:
            stage = "initial"
            field = "notified_at"
        elif alert.escalated_at is None and now - as_utc(alert.notified_at) >= timedelta(minutes=settings.alert_escalation_minutes):
            stage = "escalation"
            field = "escalated_at"
        else:
            continue
        event_id = f"{alert.id}:{stage}"
        payload = {"event_id": event_id, "stage": stage, "alert_id": alert.id,
                   "tank_id": alert.tank_id, "metric": alert.metric,
                   "severity": alert.severity, "value": alert.value, "reason": alert.reason,
                   "triggered_at": as_utc(alert.triggered_at).isoformat()}
        try:
            send(payload, event_id)
        except (OSError, TimeoutError):
            failed += 1
            continue
        setattr(alert, field, now)
        db.commit()
        sent += 1
    return {"sent": sent, "failed": failed}
