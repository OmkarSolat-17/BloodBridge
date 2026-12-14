"""Single-replica expiry scheduler for containerized PoC deployments.

Run as a dedicated service, never as a thread inside each Gunicorn worker.
The cleanup operation is idempotent and also remains available as a one-shot
Flask CLI command for cron/managed schedulers.
"""
import logging
import os
import time

from app import app
from workflow import expire_overdue_requests

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("bloodbridge.expiry_scheduler")


def main():
    interval = int(os.getenv("BLOODBRIDGE_EXPIRY_INTERVAL_SECONDS", "300"))
    if interval < 30:
        raise RuntimeError("BLOODBRIDGE_EXPIRY_INTERVAL_SECONDS must be at least 30")
    logger.info("expiry_scheduler_started interval_seconds=%s", interval)
    while True:
        try:
            with app.app_context():
                expired = expire_overdue_requests()
            logger.info("expiry_cleanup_complete expired_count=%s", expired)
        except Exception:
            logger.exception("expiry_cleanup_failed")
        time.sleep(interval)


if __name__ == "__main__":
    main()
