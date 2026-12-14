from flask import Blueprint, current_app, jsonify

from database.database import db
from database.models import Donor, BloodBank, Stock, EmergencyRequest


dashboard_bp = Blueprint(
    "dashboard",
    __name__
)


@dashboard_bp.route("/stats", methods=["GET"])
def dashboard_stats():

    total_donors = Donor.query.count()

    bank_query = BloodBank.query
    stock_query = db.session.query(db.func.sum(Stock.units_available)).join(
        BloodBank, BloodBank.id == Stock.blood_bank_id
    )
    if not current_app.config.get("DEMO_MODE", False):
        bank_query = bank_query.filter(BloodBank.verified.is_(True))
        stock_query = stock_query.filter(BloodBank.verified.is_(True))
    total_blood_banks = bank_query.count()

    total_requests = EmergencyRequest.query.count()

    total_stock = stock_query.scalar()


    return jsonify({

        "status": "success",

        "dashboard": {

            "total_donors": total_donors,

            "total_blood_banks": total_blood_banks,

            "total_emergency_requests": total_requests,

            "available_blood_units": total_stock or 0

        }

    })