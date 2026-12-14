"""Descriptive historical unmet-demand indicators, not predictions or forecasts."""
from collections import defaultdict
from datetime import date, timedelta

from flask import Blueprint, current_app, jsonify, request

from database.database import db
from database.models import DemandHistory, Prediction
from security import require_role

prediction_bp = Blueprint("predictions", __name__, url_prefix="/api/predictions")


MINIMUM_HISTORY_MONTHS = 3


def score_shortage_risk(units_requested, units_donated):
    """Descriptive threshold on aggregate history; never a future estimate."""
    if units_requested <= 0:
        return "low"
    unmet_share = max(units_requested - units_donated, 0) / units_requested
    if unmet_share >= 0.45:
        return "high"
    if unmet_share >= 0.20:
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


def _authorize_prediction_write():
    if current_app.config.get("AUTH_BYPASS", False):
        return None
    _, error = require_role("admin")
    return error


def _prediction_payload(row):
    result = row.to_dict()
    result.update({
        "method": "descriptive aggregate unmet share: 0 if requested <= 0; otherwise max(0, requested - donated) / requested",
        "thresholds": {"high": ">= 0.45", "medium": ">= 0.20 and < 0.45", "low": "< 0.20"},
        "interpretation": "Historical indicator only; not a forecast or clinical recommendation.",
        "data_source": row.data_source,
        "not_a_forecast": True,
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
    insufficient = []
    indicators = [_prediction_payload(row) for row in rows]
    if not rows and current_app.config.get("DEMO_MODE", False):
        # Read-only demo view: do not grant public users a prediction-write path.
        today = date.today()
        start = today - timedelta(days=365)
        history = DemandHistory.query.filter(DemandHistory.date >= start,
                                             DemandHistory.date <= today).all()
        groups = defaultdict(lambda: {"requested": 0, "donated": 0, "sources": set(),
                                       "dates": [], "months": set()})
        for row in history:
            group = groups[(row.region, row.blood_type)]
            group["requested"] += row.units_requested
            group["donated"] += row.units_donated
            group["sources"].add(row.data_source or "unknown source")
            group["dates"].append(row.date)
            group["months"].add((row.date.year, row.date.month))
        for (group_region, group_type), values in sorted(groups.items()):
            if region and group_region != region:
                continue
            if blood_type and group_type != blood_type.upper():
                continue
            observed_months = len(values["months"])
            if observed_months < MINIMUM_HISTORY_MONTHS:
                insufficient.append({"region": group_region, "blood_type": group_type,
                                     "observed_months": observed_months,
                                     "required_months": MINIMUM_HISTORY_MONTHS})
                continue
            sources = values["sources"]
            indicators.append({
                "id": None, "region": group_region, "blood_type": group_type,
                "risk_score": score_shortage_risk(values["requested"], values["donated"]),
                "data_source": next(iter(sources)) if len(sources) == 1 else "mixed data sources",
                "analysis_window_start": min(values["dates"]).isoformat(),
                "analysis_window_end": max(values["dates"]).isoformat(),
                "generated_at": None,
                "method": "descriptive aggregate unmet share: 0 if requested <= 0; otherwise max(0, requested - donated) / requested",
                "thresholds": {"high": ">= 0.45", "medium": ">= 0.20 and < 0.45", "low": "< 0.20"},
                "interpretation": "Historical indicator only; not a forecast or clinical recommendation.",
                "not_a_forecast": True, "observed_months": observed_months,
            })
        indicators.sort(key=lambda item: (item["region"], item["blood_type"]))
    return jsonify({"status": "success", "count": len(indicators),
                    "predictions": indicators, "insufficient_groups": insufficient,
                    "minimum_history_months": MINIMUM_HISTORY_MONTHS,
                    "disclaimer": "Descriptive historical unmet-demand indicator only; not a forecast, clinical assessment, or operational availability guarantee."})


@prediction_bp.route("/run", methods=["POST"])
def run_predictions():
    error = _authorize_prediction_write()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "JSON object required"}), 400
    days = _nonnegative_count(data.get("days", 365))
    if days is None or not 1 <= days <= 3650:
        return jsonify({"status": "error", "message": "days must be an integer from 1 to 3650"}), 400
    today = date.today()
    start = today - timedelta(days=days)
    rows = DemandHistory.query.filter(DemandHistory.date >= start,
                                      DemandHistory.date <= today).all()
    if not rows:
        return jsonify({"status": "error", "message": "No demand history in the selected window"}), 422

    totals = defaultdict(lambda: {"requested": 0, "donated": 0, "sources": set(),
                                  "dates": [], "months": set()})
    for row in rows:
        group = totals[(row.region, row.blood_type)]
        group["requested"] += row.units_requested
        group["donated"] += row.units_donated
        group["sources"].add(row.data_source or "unknown source")
        group["dates"].append(row.date)
        group["months"].add((row.date.year, row.date.month))

    sufficient_keys = {key for key, values in totals.items()
                       if len(values["months"]) >= MINIMUM_HISTORY_MONTHS}
    insufficient = [{"region": region, "blood_type": blood_type,
                     "observed_months": len(values["months"]),
                     "required_months": MINIMUM_HISTORY_MONTHS}
                    for (region, blood_type), values in totals.items()
                    if (region, blood_type) not in sufficient_keys]
    # Remove stale stored indicators for groups that no longer meet the coverage gate.
    for old in Prediction.query.all():
        if (old.region, old.blood_type) not in sufficient_keys:
            db.session.delete(old)

    created = []
    for (region, blood_type), values in totals.items():
        if (region, blood_type) not in sufficient_keys:
            continue
        score = score_shortage_risk(values["requested"], values["donated"])
        for old in Prediction.query.filter_by(region=region, blood_type=blood_type).all():
            db.session.delete(old)
        sources = values["sources"]
        data_source = next(iter(sources)) if len(sources) == 1 else "mixed data sources"
        record = Prediction(region=region, blood_type=blood_type, risk_score=score,
                            data_source=data_source,
                            analysis_window_start=min(values["dates"]),
                            analysis_window_end=max(values["dates"]))
        db.session.add(record)
        created.append(record)
    db.session.commit()
    if not created:
        return jsonify({"status": "error", "message": "Insufficient history; at least three distinct months are required for each blood group",
                        "insufficient_groups": insufficient,
                        "minimum_history_months": MINIMUM_HISTORY_MONTHS}), 422
    return jsonify({"status": "success", "message": "Historical unmet-demand indicators updated",
                    "count": len(created), "predictions": [_prediction_payload(row) for row in created],
                    "insufficient_groups": insufficient,
                    "minimum_history_months": MINIMUM_HISTORY_MONTHS,
                    "analysis_window": {"start": min(row.date for row in rows).isoformat(),
                                        "end": max(row.date for row in rows).isoformat()},
                    "method": "Descriptive ratio: 0 when requested <= 0; otherwise max(0, requested - donated) / requested. High >= 0.45, medium >= 0.20, otherwise low.",
                    "disclaimer": "Historical indicator only; not a forecast or clinical recommendation. Confirm stock directly with a blood bank."}), 201


@prediction_bp.route("/history", methods=["POST"])
def add_demand_history():
    error = _authorize_prediction_write()
    if error:
        return error
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "JSON object required"}), 400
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
