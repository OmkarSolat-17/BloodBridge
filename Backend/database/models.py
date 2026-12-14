from datetime import datetime
from database.database import db
from werkzeug.security import generate_password_hash, check_password_hash

class Donor(db.Model):
    __tablename__ = "donors"

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        unique=True,
        nullable=True)

    # Store only a SHA-256 digest of the one-time bearer capability.
    access_token_hash = db.Column(db.String(64), unique=True, nullable=True, index=True)

    name = db.Column(db.String(100), nullable=False)

    phone = db.Column(db.String(20), nullable=False)

    blood_type = db.Column(db.String(5), nullable=False)

    latitude = db.Column(db.Float, nullable=False)

    longitude = db.Column(db.Float, nullable=False)

    last_donation_date = db.Column(db.Date, nullable=True)

    total_donations = db.Column(db.Integer, default=0)

    opted_in_for_alerts = db.Column(
        db.Boolean,
        default=False,
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            # Phone and precise coordinates are private donor data. Do not
            # serialize them in public list/profile or alert responses.
            "blood_type": self.blood_type,
            "last_donation_date": (
                self.last_donation_date.isoformat()
                if self.last_donation_date
                else None
            ),
            "total_donations": self.total_donations,
            "opted_in_for_alerts": self.opted_in_for_alerts,
            "created_at": self.created_at.isoformat()
        }

class DonorConsentEvent(db.Model):
    __tablename__ = "donor_consent_events"

    id = db.Column(db.Integer, primary_key=True)
    donor_id = db.Column(db.Integer, db.ForeignKey("donors.id", ondelete="SET NULL"),
                         nullable=True, index=True)
    purpose = db.Column(db.String(80), nullable=False, default="emergency donor alerts")
    action = db.Column(db.String(20), nullable=False)  # granted or withdrawn
    notice_version = db.Column(db.String(40), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class BloodBank(db.Model):
    __tablename__ = "blood_banks"

    id = db.Column(db.Integer, primary_key=True)

    owner_user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)

    name = db.Column(db.String(150), nullable=False)

    latitude = db.Column(db.Float, nullable=False)

    longitude = db.Column(db.Float, nullable=False)

    contact_phone = db.Column(db.String(20), nullable=True)

    verified = db.Column(db.Boolean, default=False)

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "contact_phone": self.contact_phone,
            "verified": self.verified,
            "created_at": self.created_at.isoformat()
        }

class BloodBankApprovalEvent(db.Model):
    """Audit of app-level listing approval; not independent identity verification."""
    __tablename__ = "blood_bank_approval_events"

    id = db.Column(db.Integer, primary_key=True)
    blood_bank_id = db.Column(db.Integer, db.ForeignKey("blood_banks.id", ondelete="CASCADE"),
                              nullable=False, index=True)
    actor_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"),
                              nullable=True, index=True)
    previous_approved = db.Column(db.Boolean, nullable=False)
    new_approved = db.Column(db.Boolean, nullable=False)
    reason = db.Column(db.String(500), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "blood_bank_id": self.blood_bank_id,
            "actor_user_id": self.actor_user_id,
            "previous_approved": self.previous_approved,
            "new_approved": self.new_approved,
            "reason": self.reason,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Stock(db.Model):
    __tablename__ = "stock"
    __table_args__ = (db.UniqueConstraint("blood_bank_id", "blood_type", name="uq_stock_bank_group"),)

    id = db.Column(db.Integer, primary_key=True)

    blood_bank_id = db.Column(
        db.Integer,
        db.ForeignKey("blood_banks.id"),
        nullable=False
    )

    blood_type = db.Column(
        db.String(5),
        nullable=False
    )

    units_available = db.Column(
        db.Integer,
        default=0,
        nullable=False
    )

    reserved_units = db.Column(
        db.Integer,
        default=0,
        nullable=False
    )

    last_updated = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        onupdate=datetime.utcnow
    )
    source = db.Column(db.String(120), nullable=False, default="bank-submitted; unverified")
    observed_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    verification_state = db.Column(db.String(30), nullable=False, default="unverified")

    # Relationship with BloodBank
    blood_bank = db.relationship(
        "BloodBank",
        backref=db.backref(
            "stock",
            lazy=True
        )
    )

    def to_dict(self):
        return {
            "id": self.id,
            "blood_bank_id": self.blood_bank_id,
            "blood_type": self.blood_type,
            "units_available": self.units_available,
            "reserved_units": self.reserved_units,
            "last_updated": self.last_updated.isoformat() if self.last_updated else None,
            "source": self.source or "unknown source",
            "observed_at": self.observed_at.isoformat() if self.observed_at else None,
            "freshness_status": self.freshness_status,
            "verification_state": self.verification_state or "unverified"
        }

    @property
    def freshness_status(self):
        if not self.observed_at:
            return "stale"
        age_hours = (datetime.utcnow() - self.observed_at).total_seconds() / 3600
        return "fresh" if 0 <= age_hours <= 48 else "stale"

class EmergencyRequest(db.Model):
    __tablename__ = "emergency_requests"

    id = db.Column(db.Integer, primary_key=True)

    patient_name = db.Column(db.String(100), nullable=False)
    blood_type = db.Column(db.String(5), nullable=False)

    units_required = db.Column(db.Integer, nullable=False)

    hospital_name = db.Column(db.String(150), nullable=False)

    latitude = db.Column(db.Float, nullable=False)
    longitude = db.Column(db.Float, nullable=False)

    urgency = db.Column(db.String(20), default="normal", nullable=False)

    status = db.Column(db.String(20), default="pending", nullable=False)

    requester_name = db.Column(db.String(100), nullable=True)
    requester_phone = db.Column(db.String(20), nullable=True)
    raw_text = db.Column(db.Text, nullable=True)
    request_token_hash = db.Column(db.String(64), unique=True, nullable=True, index=True)
    request_token_version = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    idempotency_key_hash = db.Column(db.String(64), unique=True, nullable=True, index=True)
    idempotency_payload_hash = db.Column(db.String(64), nullable=True)
    matched_bank_id = db.Column(
        db.Integer,
        db.ForeignKey("blood_banks.id"),
        nullable=True
    )
    matched_donor_id = db.Column(
        db.Integer,
        db.ForeignKey("donors.id"),
        nullable=True
    )

    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "blood_type": self.blood_type,
            "units_required": self.units_required,
            "area": "Nearby area",
            "urgency": self.urgency,
            "urgency_level": self.urgency,
            "status": self.status,
            # Requester contact, free text and precise location remain private
            # until a real consent/authentication flow is implemented.
            "matched_bank_id": self.matched_bank_id,
            "created_at": self.created_at.isoformat() if self.created_at else None
        }

class StockReservation(db.Model):
    __tablename__ = "stock_reservations"
    __table_args__ = (db.UniqueConstraint("emergency_request_id", name="uq_reservation_request"),)

    id = db.Column(db.Integer, primary_key=True)
    emergency_request_id = db.Column(db.Integer, db.ForeignKey("emergency_requests.id"), nullable=False, index=True)
    stock_id = db.Column(db.Integer, db.ForeignKey("stock.id"), nullable=False, index=True)
    units = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="active")
    expires_at = db.Column(db.DateTime, nullable=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    stock = db.relationship("Stock")
    emergency_request = db.relationship("EmergencyRequest", backref=db.backref("reservation", uselist=False))

    def to_dict(self):
        return {"id": self.id, "emergency_request_id": self.emergency_request_id,
                "blood_bank_id": self.stock.blood_bank_id if self.stock else None,
                "blood_type": self.stock.blood_type if self.stock else None,
                "units": self.units, "status": self.status,
                "expires_at": self.expires_at.isoformat() if self.expires_at else None}


class RequestEvent(db.Model):
    __tablename__ = "request_events"

    id = db.Column(db.Integer, primary_key=True)
    emergency_request_id = db.Column(db.Integer, db.ForeignKey("emergency_requests.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type = db.Column(db.String(40), nullable=False)
    from_status = db.Column(db.String(20), nullable=True)
    to_status = db.Column(db.String(20), nullable=True)
    actor_type = db.Column(db.String(20), nullable=False, default="system")
    actor_id = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)

    def to_dict(self):
        return {"event_type": self.event_type, "from_status": self.from_status,
                "to_status": self.to_status, "actor_type": self.actor_type,
                "created_at": self.created_at.isoformat() if self.created_at else None}


class DonorResponse(db.Model):
    __tablename__ = "donor_responses"
    __table_args__ = (db.UniqueConstraint("emergency_request_id", "donor_id", name="uq_response_request_donor"),)

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    emergency_request_id = db.Column(
        db.Integer,
        db.ForeignKey("emergency_requests.id"),
        nullable=False
    )

    donor_id = db.Column(
        db.Integer,
        db.ForeignKey("donors.id"),
        nullable=False
    )

    response = db.Column(
        db.String(20),
        default="pending",
        nullable=False
    )

    responded_at = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )

    emergency_request = db.relationship(
        "EmergencyRequest",
        backref=db.backref(
            "donor_responses",
            lazy=True
        )
    )

    donor = db.relationship(
        "Donor",
        backref=db.backref(
            "emergency_responses",
            lazy=True
        )
    )

    def to_dict(self):
        return {
            "id": self.id,
            "emergency_request_id": self.emergency_request_id,
            "donor_id": self.donor_id,
            "response": self.response,
            "responded_at": (
                self.responded_at.isoformat()
                if self.responded_at
                else None
            )
        }
# ============================================================
# STEP 7A
# DONATION APPOINTMENT MODEL
# ============================================================

class Appointment(db.Model):

    __tablename__ = "appointments"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    donor_id = db.Column(
        db.Integer,
        db.ForeignKey("donors.id"),
        nullable=False
    )

    blood_bank_id = db.Column(
        db.Integer,
        db.ForeignKey("blood_banks.id"),
        nullable=False
    )

    appointment_date = db.Column(
        db.Date,
        nullable=False
    )

    appointment_time = db.Column(
        db.String(20),
        nullable=False
    )

    status = db.Column(
        db.String(20),
        default="scheduled",
        nullable=False
    )

    notes = db.Column(
        db.Text,
        nullable=True
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )


    donor = db.relationship(
        "Donor",
        backref=db.backref(
            "appointments",
            lazy=True
        )
    )


    blood_bank = db.relationship(
        "BloodBank",
        backref=db.backref(
            "appointments",
            lazy=True
        )
    )


    def to_dict(self):

        return {
            "id": self.id,

            "donor_id":
                self.donor_id,

            "blood_bank_id":
                self.blood_bank_id,

            "appointment_date":
                self.appointment_date.isoformat(),

            "appointment_time":
                self.appointment_time,

            "status":
                self.status,

            "notes":
                self.notes,

            "created_at":
                self.created_at.isoformat()
                if self.created_at
                else None
        }

class DonorAlert(db.Model):
    __tablename__ = "donor_alerts"

    id = db.Column(db.Integer, primary_key=True)

    emergency_request_id = db.Column(
        db.Integer,
        db.ForeignKey("emergency_requests.id"),
        nullable=False
    )

    donor_id = db.Column(
        db.Integer,
        db.ForeignKey("donors.id"),
        nullable=False
    )

    status = db.Column(
        db.String(20),
        default="sent",
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )

    def to_dict(self):
        return {
            "id": self.id,
            "emergency_request_id": self.emergency_request_id,
            "request_id": self.emergency_request_id,
            "status": self.status,
            # `sent` is an internal response-availability state; no SMS, push,
            # email, or other external delivery provider is connected.
            "delivery_channel": "in_app",
            "delivery_state": "available_in_app_only",
            "external_delivery": False,
            "created_at": self.created_at.isoformat()
            if self.created_at else None
        }

class DemandHistory(db.Model):
    __tablename__ = "demand_history"

    id = db.Column(db.Integer, primary_key=True)
    region = db.Column(db.String(100), nullable=False)
    blood_type = db.Column(db.String(5), nullable=False)
    date = db.Column(db.Date, nullable=False)
    units_requested = db.Column(db.Integer, nullable=False)
    units_donated = db.Column(db.Integer, nullable=False)
    data_source = db.Column(db.String(120), nullable=False, default="user-submitted historical data (unverified)")

    def to_dict(self):
        return {
            "id": self.id,
            "region": self.region,
            "blood_type": self.blood_type,
            "date": self.date.isoformat(),
            "units_requested": self.units_requested,
            "units_donated": self.units_donated,
            "data_source": self.data_source
        }

class Prediction(db.Model):
    __tablename__ = "predictions"

    id = db.Column(db.Integer, primary_key=True)
    region = db.Column(db.String(100), nullable=False)
    blood_type = db.Column(db.String(5), nullable=False)
    risk_score = db.Column(db.String(20), nullable=False)
    data_source = db.Column(db.String(120), nullable=False, default="user-submitted historical data (unverified)")
    analysis_window_start = db.Column("forecast_window_start", db.Date, nullable=True)
    analysis_window_end = db.Column("forecast_window_end", db.Date, nullable=True)
    generated_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "region": self.region,
            "blood_type": self.blood_type,
            "risk_score": self.risk_score,
            "data_source": self.data_source,
            "analysis_window_start": (
                self.analysis_window_start.isoformat()
                if self.analysis_window_start else None
            ),
            "analysis_window_end": (
                self.analysis_window_end.isoformat()
                if self.analysis_window_end else None
            ),
            "generated_at": (
                self.generated_at.isoformat()
                if self.generated_at else None
            )
        }

class RateLimitBucket(db.Model):
    __tablename__ = "rate_limit_buckets"
    __table_args__ = (db.UniqueConstraint("bucket_key", "window_start", name="uq_rate_limit_bucket_window"),)

    id = db.Column(db.Integer, primary_key=True)
    bucket_key = db.Column(db.String(64), nullable=False, index=True)
    window_start = db.Column(db.DateTime, nullable=False, index=True)
    request_count = db.Column(db.Integer, nullable=False, default=0)


class User(db.Model):

    __tablename__ = "users"

    donor_profile = db.relationship(
        "Donor",
        backref="user",
        uselist=False)

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    name = db.Column(
        db.String(100),
        nullable=False
    )

    email = db.Column(
        db.String(120),
        unique=True,
        nullable=False
    )

    password = db.Column(
        db.String(255),
        nullable=False
    )

    role = db.Column(
        db.String(20),
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )


    def set_password(self, password):
        self.password = generate_password_hash(password)


    def check_password(self, password):
        return check_password_hash(
            self.password,
            password
        )


    def to_dict(self):

        return {
            "id": self.id,
            "name": self.name,
            "email": self.email,
            "role": self.role
        }
