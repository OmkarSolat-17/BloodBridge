"""Shared persistence helpers for request lifecycle events and reservations."""
from datetime import datetime, timedelta

from database.database import db
from database.models import (DonorAlert, EmergencyRequest, RequestEvent,
                             Stock, StockReservation)


RESERVATION_TTL_HOURS = 24
REQUEST_TTL_HOURS = 24


def record_request_event(emergency_request_id, event_type, from_status=None,
                         to_status=None, actor_type="system", actor_id=None):
    db.session.add(RequestEvent(
        emergency_request_id=emergency_request_id,
        event_type=event_type,
        from_status=from_status,
        to_status=to_status,
        actor_type=actor_type,
        actor_id=actor_id,
    ))


def create_stock_reservation(emergency, stock):
    now = datetime.utcnow()
    request_deadline = emergency.created_at + timedelta(hours=REQUEST_TTL_HOURS)
    reservation = StockReservation(
        emergency_request_id=emergency.id,
        stock_id=stock.id,
        units=emergency.units_required,
        status="active",
        expires_at=min(now + timedelta(hours=RESERVATION_TTL_HOURS), request_deadline),
    )
    db.session.add(reservation)
    return reservation


def expire_overdue_requests(now=None):
    """Release stale app-side holds and close old open requests.

    Invoke via the CLI (`flask expire-overdue-requests`) or the separate
    single-replica scheduler service. The service must be monitored by its operator.
    """
    now = now or datetime.utcnow()
    request_cutoff = now - timedelta(hours=REQUEST_TTL_HOURS)
    candidates = EmergencyRequest.query.filter(
        EmergencyRequest.status.in_(("pending", "matched_bank", "matched_donor")),
        EmergencyRequest.created_at <= request_cutoff,
    ).order_by(EmergencyRequest.created_at.asc()).all()
    expired = 0
    for emergency in candidates:
        previous_status = emergency.status
        changed = EmergencyRequest.query.filter_by(
            id=emergency.id, status=previous_status
        ).update({EmergencyRequest.status: "expired"}, synchronize_session=False)
        if not changed:
            db.session.rollback()
            continue
        reservation = StockReservation.query.filter_by(
            emergency_request_id=emergency.id, status="active"
        ).first()
        if reservation:
            reserved = StockReservation.query.filter_by(
                id=reservation.id, status="active"
            ).update({StockReservation.status: "released"}, synchronize_session=False)
            if not reserved:
                db.session.rollback()
                continue
            stock = db.session.get(Stock, reservation.stock_id)
            if stock:
                stock.reserved_units = max(0, (stock.reserved_units or 0) - reservation.units)
                stock.units_available += reservation.units
        elif previous_status == "matched_bank" and emergency.matched_bank_id:
            # Compatibility for old matched requests without reservation rows.
            stock = Stock.query.filter_by(
                blood_bank_id=emergency.matched_bank_id,
                blood_type=emergency.blood_type,
            ).first()
            if stock:
                stock.reserved_units = max(0, (stock.reserved_units or 0) - emergency.units_required)
                stock.units_available += emergency.units_required
        if previous_status == "matched_bank":
            emergency.matched_bank_id = None
        if previous_status == "matched_donor":
            emergency.matched_donor_id = None
        DonorAlert.query.filter_by(
            emergency_request_id=emergency.id, status="sent"
        ).update({DonorAlert.status: "expired"}, synchronize_session=False)
        record_request_event(emergency.id, "expired", previous_status, "expired",
                             actor_type="system")
        db.session.commit()
        expired += 1
    return expired
