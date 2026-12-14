"""Transparent, rule-based shortage risk estimates (not a clinical forecast)."""
from collections import defaultdict
from datetime import date, timedelta

from flask import Blueprint, jsonify, request

from database.database import db
from database.models import DemandHistory, Prediction

prediction_bp = Blueprint("predictions", __name__, url_prefix="/api/predictions")


def score_shortage_risk(units_requested, units_donated, seasonal_factor=1.0):
    if units_requested <= 0:
        return "low"
    unmet_share = max(units_requested - units_donated, 0) / units_requested
    # Seasonal factor only nudges the category; it cannot establish causation.
    adjusted = unmet_share + max(0.0, seasonal_factor - 1.0) * 0.15
    if adjusted >= 0.45:
        return "high"
    if adjusted >= 0.20:
        return "medium"
    return "low"


def _nonnegative_count(value):
    if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
        return None
    if isinstance(value, str) and not value.strip().isdigit():
        return None
    try:
        result = int(value)
        return result if result >= 0 else None
    except (TypeError, ValueError):
        return None


def _prediction_payload(row):
    result = row.to_dict()
    result.update({
        "method": "historical supply-gap heuristic with a light seasonal demand adjustment",
        "data_source": row.data_source,
        "not_a_guarantee": True,
    })
    return result


@prediction_bp.route("/dashboard", methods=["GET"])
def prediction_dashboard():
    region = request.args.get("region")
    blood_type = request.args.get("blood_type")
    query = Prediction.query
    if region:
        query = query.filter_by(region=region)
    if blood_type:
        query = query.filter_by(blood_type=blood_type.upper())
    # Keep latest score per (region, blood group) rather than showing old runs.
    latest = {}
    for row in query.order_by(Prediction.generated_at.desc()).all():
        latest.setdefault((row.region, row.blood_type), row)
    rows = sorted(latest.values(), key=lambda row: (row.region, row.blood_type))
    return jsonify({"status": "success", "count": len(rows),
                    "predictions": [_prediction_payload(row) for row in rows],
                    "disclaimer": "Heuristic planning signal from available history, not a medical or guaranteed forecast."})


@prediction_bp.route("/run", methods=["POST"])
def run_predictions():
    data = request.get_json(silent=True) or {}
    days = _nonnegative_count(data.get("days", 365))
    if days is None or not 1 <= days <= 3650:
        return jsonify({"status": "error", "message": "days must be an integer from 1 to 3650"}), 400
    today = date.today()
    start = today - timedelta(days=days)
    rows = DemandHistory.query.filter(DemandHistory.date >= start).all()
    if not rows:
        return jsonify({"status": "error", "message": "No demand history in the selected window"}), 422

    totals = defaultdict(lambda: {"requested": 0, "donated": 0, "sources": set(), "by_month": defaultdict(lambda: {"requested": 0, "donated": 0})})
    for row in rows:
        group = totals[(row.region, row.blood_type)]
        group["requested"] += row.units_requested
        group["donated"] += row.units_donated
        group["sources"].add(row.data_source or "unknown source")
        group["by_month"][row.date.month]["requested"] += row.units_requested
        group["by_month"][row.date.month]["donated"] += row.units_donated

    forecast_start, forecast_end = today + timedelta(days=1), today + timedelta(days=28)
    created = []
    for (region, blood_type), values in totals.items():
        monthly = values["by_month"]
        current = monthly.get(today.month)
        seasonal_factor = 1.0
        if current and values["requested"] > 0:
            month_count = max(1, len(monthly))
            average_monthly = values["requested"] / month_count
            seasonal_factor = current["requested"] / average_monthly if average_monthly else 1.0
        score = score_shortage_risk(values["requested"], values["donated"], seasonal_factor)
        existing = Prediction.query.filter_by(region=region, blood_type=blood_type).all()
        for old in existing:
            db.session.delete(old)
        sources = values["sources"]
        data_source = next(iter(sources)) if len(sources) == 1 else "mixed data sources"
        record = Prediction(region=region, blood_type=blood_type, risk_score=score,
                            data_source=data_source,
                            forecast_window_start=forecast_start, forecast_window_end=forecast_end)
        db.session.add(record)
        created.append(record)
    db.session.commit()
    return jsonify({"status": "success", "message": "Heuristic risk assessment generated",
                    "count": len(created), "predictions": [_prediction_payload(row) for row in created],
                    "method": "heuristic: 12-month historical supply-gap with a light monthly demand adjustment",
                    "disclaimer": "A planning heuristic only; confirm all stock directly with a blood bank."}), 201


@prediction_bp.route("/history", methods=["POST"])
def add_demand_history():
    data = request.get_json(silent=True) or {}
    required = ("region", "blood_type", "date", "units_requested", "units_donated")
    missing = [field for field in required if field not in data]
    if missing:
        return jsonify({"status": "error", "message": f"Missing fields: {', '.join(missing)}"}), 400
    try:
        history_date = date.fromisoformat(data["date"])
        requested = _nonnegative_count(data["units_requested"])
        donated = _nonnegative_count(data["units_donated"])
        if requested is None or donated is None:
            raise ValueError
    except (TypeError, ValueError):
        return jsonify({"status": "error", "message": "Provide a valid YYYY-MM-DD date and non-negative integer unit counts"}), 400
    blood_type = str(data["blood_type"]).upper()
    if blood_type not in {"O-", "O+", "A-", "A+", "B-", "B+", "AB-", "AB+"}:
        return jsonify({"status": "error", "message": "Invalid blood_type"}), 400
    row = DemandHistory(region=str(data["region"]).strip()[:100], blood_type=blood_type,
                        date=history_date, units_requested=requested, units_donated=donated,
                        data_source="user-submitted historical data (unverified)")
    db.session.add(row)
    db.session.commit()
    return jsonify({"status": "success", "history": row.to_dict()}), 201
