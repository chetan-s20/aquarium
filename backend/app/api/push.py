"""Subscribe a signed-in operator's browser and send a requested test push."""
import base64
import binascii

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from pywebpush import WebPushException
from requests.exceptions import RequestException
from sqlalchemy.orm import Session

from app.auth import require_user
from app.config import settings
from app.db import get_db
from app.models import PushSubscription, User
from app.services.push import expired, push_enabled, remove_subscription, send_push, valid_endpoint

router = APIRouter(prefix="/notifications", tags=["notifications"])


class Endpoint(BaseModel):
    endpoint: str = Field(min_length=8, max_length=1800)

    @field_validator("endpoint")
    @classmethod
    def check_endpoint(cls, endpoint):
        if not valid_endpoint(endpoint):
            raise ValueError("Unsupported browser push endpoint")
        return endpoint


class SubscriptionIn(Endpoint):
    keys: dict[str, str]

    @field_validator("keys")
    @classmethod
    def check_keys(cls, keys):
        try:
            for name, size in [("p256dh", 65), ("auth", 16)]:
                encoded = keys[name]
                if len(encoded) > 100 or len(base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)) != size:
                    raise ValueError("Invalid browser push key")
        except (KeyError, binascii.Error):
            raise ValueError("Invalid browser push keys")
        return {name: keys[name] for name in ("p256dh", "auth")}


@router.get("/config")
def config(_user: User = Depends(require_user)):
    return {"enabled": push_enabled(), "public_key": settings.push_vapid_public_key}


@router.post("/subscribe")
def subscribe(body: SubscriptionIn, db: Session = Depends(get_db), user: User = Depends(require_user)):
    if not push_enabled():
        raise HTTPException(503, "Push notifications are not configured")
    subscription = db.query(PushSubscription).filter_by(endpoint=body.endpoint).one_or_none()
    if subscription and subscription.user_id != user.id:
        raise HTTPException(409, "This browser belongs to another account")
    if subscription:
        subscription.keys = body.keys
    else:
        db.add(PushSubscription(user_id=user.id, endpoint=body.endpoint, keys=body.keys))
    db.commit()
    return {"enabled": True}


@router.post("/unsubscribe")
def unsubscribe(body: Endpoint, db: Session = Depends(get_db), user: User = Depends(require_user)):
    subscription = db.query(PushSubscription).filter_by(endpoint=body.endpoint, user_id=user.id).one_or_none()
    if subscription:
        remove_subscription(db, subscription)
    return {"enabled": False}


@router.post("/test")
def test_notification(body: Endpoint, db: Session = Depends(get_db), user: User = Depends(require_user)):
    subscription = db.query(PushSubscription).filter_by(endpoint=body.endpoint, user_id=user.id).one_or_none()
    if not subscription or not push_enabled():
        raise HTTPException(404, "Enable notifications on this device first")
    try:
        send_push(subscription, {"title": "FISHUT", "body": "Phone alerts are connected.", "tag": "test", "path": "/"})
    except WebPushException as exc:
        if expired(exc):
            remove_subscription(db, subscription)
            raise HTTPException(410, "Subscription expired; enable notifications again")
        raise HTTPException(503, "Push service could not deliver the test")
    except (RequestException, OSError, ValueError):
        raise HTTPException(503, "Push service could not deliver the test")
    return {"sent": True}
