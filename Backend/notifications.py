"""Notification channel boundary for BloodBridge.

The current adapter writes a durable in-app inbox row only. It never sends
SMS, push, email, WhatsApp, or data to an external provider. Any future adapter
must be selected explicitly, audited for consent, and tested by a partner.
"""
from typing import Protocol

from database.database import db
from database.models import DonorAlert


class NotificationAdapter(Protocol):
    """Contract for enqueuing a recipient notification without leaking PII."""

    channel: str
    delivery_state: str
    external_delivery: bool

    def enqueue(self, emergency_request_id, donor_id): ...

    def response_metadata(self): ...


class InAppInboxAdapter(NotificationAdapter):
    """Persist a donor-facing in-app alert without external delivery."""

    channel = "in_app"
    delivery_state = "available_in_app_only"
    external_delivery = False

    def enqueue(self, emergency_request_id, donor_id):
        alert = DonorAlert(
            emergency_request_id=emergency_request_id,
            donor_id=donor_id,
            # Legacy state used by the response workflow: this means the row is
            # actionable in the in-app inbox, not that an external message sent.
            status="sent",
        )
        db.session.add(alert)
        return alert

    def response_metadata(self):
        return {
            "delivery_channel": self.channel,
            "delivery_state": self.delivery_state,
            "external_delivery": self.external_delivery,
        }
