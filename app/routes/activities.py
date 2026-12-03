from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from app.extensions import db
from app.models import ActivityRecord, utcnow
from app.services.auth_service import resolve_active_patient, get_accessible_patients
from app.services.activity_service import summarize_patient_activity, rule_based_activity_classifier
from app.services.alert_service import evaluate_activity_alerts

activities_bp = Blueprint("activities", __name__)


@activities_bp.route("/activities", methods=["GET", "POST"])
@login_required
def index():
    patient = resolve_active_patient(current_user)
    accessible_patients = get_accessible_patients(current_user)
    if not patient:
        return render_template("activities.html", patient=None, accessible_patients=accessible_patients)

    classifier_result = None

    if request.method == "POST":
        action = request.form.get("action", "log_activity")

        if action == "classify_demo":
            try:
                hip_angle = float(request.form.get("hip_angle", 22))
                knee_angle = float(request.form.get("knee_angle", 38))
                imu_mag = float(request.form.get("imu_accel", 11.2))
                foot_press = float(request.form.get("foot_pressure", 34))
            except (TypeError, ValueError):
                flash("Please enter valid numeric parameters for the classifier demonstration.", "danger")
                return redirect(url_for("activities.index"))

            classifier_result = rule_based_activity_classifier(hip_angle, knee_angle, imu_mag, foot_press)
            if request.form.get("save_prediction") == "1":
                rec = ActivityRecord(
                    patient_id=patient.id,
                    activity_type=classifier_result["predicted_activity"],
                    duration_minutes=int(request.form.get("duration_minutes") or 10),
                    steps=int(request.form.get("steps") or (650 if classifier_result["predicted_activity"] == "walking" else 0)),
                    estimated_distance_m=480.0 if classifier_result["predicted_activity"] == "walking" else 0.0,
                    estimated_calories=25.0 if classifier_result["predicted_activity"] == "walking" else 8.0,
                    confidence_pct=classifier_result["confidence_pct"],
                    source="rule_based_classifier",
                    is_experimental=classifier_result["is_experimental"],
                    is_simulated=True,
                    notes=classifier_result["rationale"],
                    recorded_at=utcnow(),
                )
                db.session.add(rec)
                evaluate_activity_alerts(patient, rec)
                db.session.commit()
                flash("Simulated classifier result recorded.", "success")

        else:
            a_type = request.form.get("activity_type")
            if a_type not in ActivityRecord.SUPPORTED_ACTIVITIES:
                flash("Unsupported activity type.", "danger")
                return redirect(url_for("activities.index"))

            duration = max(0, request.form.get("duration_minutes", type=int) or 0)
            steps = max(0, request.form.get("steps", type=int) or 0)
            distance = max(0.0, request.form.get("estimated_distance_m", type=float) or round(steps * 0.72, 1))
            calories = max(0.0, request.form.get("estimated_calories", type=float) or round(duration * 3.2, 1))
            source = request.form.get("source") or "manual"
            if source not in ("manual", "simulated"):
                source = "manual"

            rec = ActivityRecord(
                patient_id=patient.id,
                activity_type=a_type,
                duration_minutes=duration,
                steps=steps,
                estimated_distance_m=distance,
                estimated_calories=calories,
                confidence_pct=100.0 if source == "manual" else 85.0,
                source=source,
                is_experimental=(a_type in ActivityRecord.EXPERIMENTAL_ACTIVITIES),
                is_simulated=(source == "simulated"),
                notes=(request.form.get("notes") or "").strip(),
                recorded_at=utcnow(),
            )
            db.session.add(rec)
            evaluate_activity_alerts(patient, rec)
            db.session.commit()
            flash(f"Activity '{a_type.replace('_', ' ').title()}' logged.", "success")
            return redirect(url_for("activities.index"))

    summary = summarize_patient_activity(patient.id)
    history = (
        ActivityRecord.query.filter_by(patient_id=patient.id)
        .order_by(ActivityRecord.recorded_at.desc())
        .limit(40)
        .all()
    )

    return render_template(
        "activities.html",
        patient=patient,
        accessible_patients=accessible_patients,
        summary=summary,
        history=history,
        supported_activities=ActivityRecord.SUPPORTED_ACTIVITIES,
        experimental_activities=ActivityRecord.EXPERIMENTAL_ACTIVITIES,
        classifier_result=classifier_result,
    )
