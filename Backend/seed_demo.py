"""Clearly marked, deterministic synthetic data for a local/demo installation."""
from datetime import date, timedelta

from database.database import db
from database.models import (BloodBank, DemandHistory, Donor, DonorConsentEvent,
                             Prediction, Stock)

BLOOD_TYPES = ("O-", "O+", "A-", "A+", "B-", "B+", "AB-", "AB+")


def seed_demo_data():
    if BloodBank.query.first() or Donor.query.first() or DemandHistory.query.first():
        return

    banks = [
        BloodBank(name="Demo · Surat Civil Hospital Blood Centre", latitude=21.1890,
                  longitude=72.8140, contact_phone="0261 224 4456", verified=False),
        BloodBank(name="Demo · Athwa Community Blood Bank", latitude=21.1750,
                  longitude=72.8070, contact_phone="0261 246 1180", verified=False),
        BloodBank(name="Demo · Adajan Regional Blood Centre", latitude=21.2030,
                  longitude=72.7930, contact_phone="0261 278 3321", verified=False),
    ]
    db.session.add_all(banks)
    db.session.flush()
    # Synthetic inventory. O-negative intentionally has only one unit at each
    # site so a two-unit request demonstrates the donor fallback safely.
    for bank_index, bank in enumerate(banks):
        for blood_type in BLOOD_TYPES:
            if blood_type == "O-":
                units = 1
            else:
                units = max(1, ((bank_index + 2) * (BLOOD_TYPES.index(blood_type) + 1)) % 9)
            db.session.add(Stock(blood_bank_id=bank.id, blood_type=blood_type,
                                 units_available=units, reserved_units=0,
                                 source="simulated demo data", verification_state="simulated"))

    donors = [
        Donor(name="Demo Donor A", phone="+91 90000 10001", blood_type="O-",
              latitude=21.1800, longitude=72.8200, total_donations=2,
              opted_in_for_alerts=True),
        Donor(name="Demo Donor B", phone="+91 90000 10002", blood_type="O-",
              latitude=21.1660, longitude=72.8350, total_donations=4,
              opted_in_for_alerts=True),
        Donor(name="Demo Donor C", phone="+91 90000 10003", blood_type="A+",
              latitude=21.1980, longitude=72.8090, total_donations=1,
              opted_in_for_alerts=True),
        Donor(name="Demo Donor D", phone="+91 90000 10004", blood_type="O+",
              latitude=21.2120, longitude=72.8040, total_donations=3,
              opted_in_for_alerts=True),
        Donor(name="Demo Donor E · Resting", phone="+91 90000 10005", blood_type="O-",
              latitude=21.1700, longitude=72.8260,
              last_donation_date=date.today() - timedelta(days=25), total_donations=3,
              opted_in_for_alerts=True),
    ]
    db.session.add_all(donors)
    db.session.flush()
    for donor in donors:
        if donor.opted_in_for_alerts:
            db.session.add(DonorConsentEvent(
                donor_id=donor.id, purpose="demo in-app emergency alerts",
                action="granted", notice_version="simulated-demo-consent-v1",
            ))

    # Synthetic 12-month historical demand series. Clearly identified as demo
    # data in dashboard labels; no live e-RaktKosh connection is implied.
    today = date.today()
    for month_offset in range(12):
        month_date = today - timedelta(days=30 * month_offset)
        for blood_type in BLOOD_TYPES:
            requested = 18 + (BLOOD_TYPES.index(blood_type) % 4) * 4
            # Low O-negative donations deliberately create high risk for demo.
            if blood_type == "O-":
                donated = 5 + (month_offset % 3)
            else:
                donated = requested - (month_offset % 5) - 1
            db.session.add(DemandHistory(region="Surat", blood_type=blood_type,
                                         date=month_date, units_requested=requested,
                                         units_donated=donated,
                                         data_source="simulated demo data"))
    db.session.commit()
