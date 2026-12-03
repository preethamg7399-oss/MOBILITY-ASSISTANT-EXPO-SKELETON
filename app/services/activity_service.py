from datetime import datetime, timedelta
from app.models import ActivityRecord


def summarize_patient_activity(patient_id: int) -> dict:
    """Compute daily and weekly activity summaries from persisted ActivityRecords."""
    now = datetime.utcnow()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = today_start - timedelta(days=6)

    records = (
        ActivityRecord.query.filter(
            ActivityRecord.patient_id == patient_id,
            ActivityRecord.recorded_at >= week_start,
        )
        .order_by(ActivityRecord.recorded_at.desc())
        .all()
    )

    today_records = [r for r in records if r.recorded_at >= today_start]
    latest = records[0] if records else None

    daily_steps = sum(r.steps or 0 for r in today_records)
    daily_walking_minutes = sum(r.duration_minutes or 0 for r in today_records if r.activity_type == "walking")
    daily_active_minutes = sum(
        r.duration_minutes or 0 for r in today_records if r.activity_type not in ("sitting", "resting", "sleeping")
    )
    daily_distance_m = round(sum(r.estimated_distance_m or 0.0 for r in today_records), 1)
    daily_calories = round(sum(r.estimated_calories or 0.0 for r in today_records), 1)

    weekly_steps = sum(r.steps or 0 for r in records)
    weekly_distance_m = round(sum(r.estimated_distance_m or 0.0 for r in records), 1)
    weekly_calories = round(sum(r.estimated_calories or 0.0 for r in records), 1)
    weekly_active_minutes = sum(
        r.duration_minutes or 0 for r in records if r.activity_type not in ("sitting", "resting", "sleeping")
    )

    # Breakdown by day for weekly chart
    daily_buckets = {}
    for i in range(6, -1, -1):
        d = (today_start - timedelta(days=i)).date().isoformat()
        daily_buckets[d] = {"steps": 0, "active_minutes": 0, "calories": 0.0}

    for r in records:
        d_key = r.recorded_at.date().isoformat()
        if d_key in daily_buckets:
            daily_buckets[d_key]["steps"] += r.steps or 0
            if r.activity_type not in ("sitting", "resting", "sleeping"):
                daily_buckets[d_key]["active_minutes"] += r.duration_minutes or 0
            daily_buckets[d_key]["calories"] += r.estimated_calories or 0.0

    return {
        "latest": latest,
        "daily": {
            "steps": daily_steps,
            "walking_minutes": daily_walking_minutes,
            "active_minutes": daily_active_minutes,
            "distance_m": daily_distance_m,
            "distance_km": round(daily_distance_m / 1000.0, 2),
            "calories": daily_calories,
        },
        "weekly": {
            "steps": weekly_steps,
            "active_minutes": weekly_active_minutes,
            "distance_km": round(weekly_distance_m / 1000.0, 2),
            "calories": weekly_calories,
            "labels": list(daily_buckets.keys()),
            "steps_series": [v["steps"] for v in daily_buckets.values()],
            "minutes_series": [v["active_minutes"] for v in daily_buckets.values()],
        },
    }


def rule_based_activity_classifier(
    hip_angle_deg: float,
    knee_angle_deg: float,
    imu_accel_mag: float,
    foot_pressure_kpa: float,
) -> dict:
    """
    Rule-based / simulated activity classification demonstration module.
    NOTE: This is a transparent rule-based heuristic for software prototyping ONLY.
    It is NOT a trained machine-learning model and does NOT provide clinical diagnoses.
    """
    if imu_accel_mag > 24.0 and foot_pressure_kpa < 5.0:
        activity = "possible_fall"
        confidence = 72.0
        experimental = False
        rationale = "High acceleration spike followed by low foot contact load (rule-based threshold)."
    elif foot_pressure_kpa > 45.0 and imu_accel_mag > 14.5:
        activity = "running"
        confidence = 61.0
        experimental = True
        rationale = "Experimental classification: elevated cadence/impact pattern. Not validated for exoskeleton running."
    elif knee_angle_deg > 58.0 and foot_pressure_kpa > 30.0 and imu_accel_mag > 10.5:
        activity = "climbing_stairs"
        confidence = 65.0
        experimental = True
        rationale = "Experimental classification: high knee flexion under foot load. Not validated for unsupervised stair climbing."
    elif imu_accel_mag > 10.2 and foot_pressure_kpa > 15.0 and knee_angle_deg >= 20.0:
        activity = "walking"
        confidence = 84.0
        experimental = False
        rationale = "Periodic knee flexion with alternating foot load and moderate IMU motion."
    elif hip_angle_deg < 20.0 and knee_angle_deg < 15.0 and foot_pressure_kpa >= 20.0:
        activity = "standing"
        confidence = 88.0
        experimental = False
        rationale = "Upright hip/knee posture with sustained ground contact pressure."
    elif hip_angle_deg >= 65.0 and foot_pressure_kpa < 25.0:
        activity = "sitting"
        confidence = 86.0
        experimental = False
        rationale = "Flexed hip angle with reduced foot load."
    else:
        activity = "resting"
        confidence = 78.0
        experimental = False
        rationale = "Low IMU variance and low joint motion."

    return {
        "predicted_activity": activity,
        "confidence_pct": confidence,
        "source": "rule_based_classifier",
        "is_experimental": experimental,
        "is_simulated": True,
        "rationale": rationale,
        "model_disclaimer": "Rule-based heuristic demonstration only; no trained ML model is deployed.",
    }
