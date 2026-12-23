"""Run periodic device checks and optional critical-alert webhook deliveries."""
import logging
import time

from app.config import settings
from app.db import SessionLocal
from app.services.alerts import evaluate_device_offline
from app.services.notifications import deliver_alerts


def main():
    logging.basicConfig(level=logging.INFO)
    while True:
        try:
            with SessionLocal() as db:
                evaluate_device_offline(db)
                if settings.alert_webhook_url:
                    result = deliver_alerts(db)
                    if result["sent"] or result["failed"]:
                        logging.info("Alert delivery %s", result)
        except Exception as exc:
            # Do not expose webhook URLs or tokens in logs.
            logging.error("Alert worker failed: %s", type(exc).__name__)
        time.sleep(15)


if __name__ == "__main__":
    main()
