"""Account-linked browser push, delivered once per alert and subscription."""
import json
from urllib.parse import urlsplit

from pywebpush import WebPushException, webpush
from requests.exceptions import RequestException
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Alert, PushDelivery, PushSubscription


def push_enabled() -> bool:
    return bool(settings.push_vapid_private_key and settings.push_vapid_public_key)


def valid_endpoint(endpoint: str) -> bool:
    try:
        url = urlsplit(endpoint)
        host = url.hostname or ""
        allowed = (host == "fcm.googleapis.com" or host == "updates.push.services.mozilla.com"
                   or host.endswith(".push.services.mozilla.com") or host == "web.push.apple.com"
                   or host.endswith(".push.apple.com") or host.endswith(".notify.windows.com")
                   or host.endswith(".wns.windows.com"))
        return bool(allowed and url.scheme == "https" and url.port in (None, 443)
                    and not url.username and not url.password and not url.fragment and url.path)
    except ValueError:
        return False


def send_push(subscription: PushSubscription, payload: dict) -> None:
    if not valid_endpoint(subscription.endpoint):
        raise ValueError("Unsupported push provider")
    webpush(subscription_info={"endpoint": subscription.endpoint, "keys": subscription.keys},
            data=json.dumps(payload), vapid_private_key=settings.push_vapid_private_key,
            vapid_claims={"sub": settings.push_vapid_subject}, ttl=3600, timeout=12)


def expired(exc: WebPushException) -> bool:
    return exc.response is not None and exc.response.status_code in (404, 410)


def remove_subscription(db: Session, subscription: PushSubscription) -> None:
    db.query(PushDelivery).filter_by(subscription_id=subscription.id).delete()
    db.delete(subscription)
    db.commit()


def deliver_push_alerts(db: Session, send=send_push) -> dict:
    sent = failed = 0
    for subscription in db.query(PushSubscription).all():
        delivered = db.query(PushDelivery.alert_id).filter_by(subscription_id=subscription.id)
        pending = db.query(Alert).filter(Alert.triggered_at >= subscription.created_at,
                                        Alert.id.not_in(delivered)).order_by(Alert.triggered_at).limit(100).all()
        for alert in pending:
            payload = {"title": f"FISHUT · {alert.severity.upper()}", "body": alert.reason,
                       "tag": alert.id, "path": f"/#/tank/{alert.tank_id}"}
            try:
                send(subscription, payload)
            except WebPushException as exc:
                if expired(exc):
                    remove_subscription(db, subscription)
                    break
                failed += 1
                break
            except (RequestException, OSError, ValueError):
                failed += 1
                break
            db.add(PushDelivery(subscription_id=subscription.id, alert_id=alert.id))
            db.commit()
            sent += 1
    return {"sent": sent, "failed": failed}
