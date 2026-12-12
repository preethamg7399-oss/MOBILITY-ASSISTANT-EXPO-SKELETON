from datetime import datetime, timedelta
from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from app.extensions import db
from app.models import HealthRecord, EmergencyAlert, Device, utcnow
from app.services.auth_service import resolve_active_patient, get_accessible_patients
from app.services.alert_service import evaluate_health_record_alerts
from app.services.calleton_service import trigger_local_emergency, validate_and_process_vital
from app.services.privops_service import log_access

health_bp = Blueprint("health", __name__)

PARAMETER_UNITS = {
    "heart_rate": "BPM",
    "blood_pressure": "mmHg",
    "spo2": "%",
    "temperature": "C",
    "blood_glucose_fasting": "mg/dL",
    "blood_glucose_post_meal": "mg/dL",
    "irregular_heartbeat": "symptom_log",
}


@health_bp.route("/health", methods=["GET", "POST"])
@login_required
def index():
    patient = resolve_active_patient(current_user)
    accessible_patients = get_accessible_patients(current_user)
    if not patient:
        flash("No patient profile assigned yet.", "info")
        return render_template("health.html", patient=None, accessible_patients=accessible_patients)

    if request.method == "POST":
        action = request.form.get("action", "manual_entry")
        if action == "local_sos":
            dev = Device.query.filter_by(patient_id=patient.id).first()
            trigger_local_emergency(
                patient=patient,
                alert_type="manual_sos",
                message="Local Patient SOS Warning Activated (Works Offline)",
                reason="Patient/Caregiver triggered local emergency button",
                device=dev,
                severity="P0",
                is_simulated=False,
            )
            flash("LOCAL EMERGENCY ALARM ACTIVATED (works offline) & queued as P0 in WINS.", "danger")
            return redirect(url_for("health.index"))

        if action == "irregular_heartbeat":
            symptoms = request.form.getlist("symptoms")
            notes = (request.form.get("notes") or "").strip()
            if not symptoms and not notes:
                flash("Please select at least one symptom or add notes.", "warning")
                return redirect(url_for("health.index"))

            rec = HealthRecord(
                patient_id=patient.id,
                recorded_by_user_id=current_user.id,
                parameter_type="irregular_heartbeat",
                unit="symptom_log",
                source="caregiver" if current_user.role == "caregiver" else "manual",
                symptoms=", ".join(symptoms) if symptoms else "Reported notes",
                notes=notes,
                is_simulated=False,
                recorded_at=utcnow(),
            )
            db.session.add(rec)
            evaluate_health_record_alerts(patient, rec)
            db.session.commit()
            flash("Irregular heartbeat symptom report logged for clinician review.", "success")
            return redirect(url_for("health.index"))

        # Manual health reading entry
        param = request.form.get("parameter_type")
        if param not in HealthRecord.VALID_PARAMETERS or param == "irregular_heartbeat":
            flash("Invalid health parameter selected.", "danger")
            return redirect(url_for("health.index"))

        try:
            val1 = float(request.form.get("value_primary"))
        except (TypeError, ValueError):
            flash("Please enter a valid numeric reading value.", "danger")
            return redirect(url_for("health.index"))

        val2 = None
        if param == "blood_pressure":
            try:
                val2 = float(request.form.get("value_secondary"))
            except (TypeError, ValueError):
                flash("Diastolic blood pressure is required for blood pressure entries.", "danger")
                return redirect(url_for("health.index"))

        unit = (request.form.get("unit") or PARAMETER_UNITS.get(param, "")).strip()
        source = request.form.get("source") or ("caregiver" if current_user.role == "caregiver" else "manual")
        if source not in HealthRecord.VALID_SOURCES:
            source = "manual"

        date_str = request.form.get("recorded_date")
        time_str = request.form.get("recorded_time")
        recorded_at = utcnow()
        if date_str:
            try:
                t_part = time_str or "12:00"
                recorded_at = datetime.strptime(f"{date_str} {t_part}", "%Y-%m-%d %H:%M")
            except ValueError:
                pass

        rec = HealthRecord(
            patient_id=patient.id,
            recorded_by_user_id=current_user.id,
            parameter_type=param,
            value_primary=val1,
            value_secondary=val2,
            unit=unit,
            source=source,
            notes=(request.form.get("notes") or "").strip(),
            is_simulated=(source == "sensor_simulated"),
            recorded_at=recorded_at,
        )
        db.session.add(rec)
        evaluate_health_record_alerts(patient, rec)
        db.session.commit()
        if param in ("heart_rate", "spo2", "temperature"):
            # Also queue in WINS P2 pipeline for offline resilience
            from app.wins.storage import enqueue_record
            dev = Device.query.filter_by(patient_id=patient.id).first()
            enqueue_record(
                device_uid=dev.device_uid if dev else f"PAT-{patient.id}",
                device_id=dev.id if dev else None,
                patient_id=patient.id,
                record_type="health_reading",
                priority="P2",
                payload=rec.to_dict(),
                deadline_seconds=120,
            )
        flash("Health reading saved successfully.", "success")
        return redirect(url_for("health.index"))

    # Query records for display and charts
    all_records = (
        HealthRecord.query.filter_by(patient_id=patient.id)
        .order_by(HealthRecord.recorded_at.desc())
        .limit(100)
        .all()
    )

    def _series(p_type, limit=14):
        items = (
            HealthRecord.query.filter_by(patient_id=patient.id, parameter_type=p_type)
            .order_by(HealthRecord.recorded_at.desc())
            .limit(limit)
            .all()
        )[::-1]
        return items

    hr_all = _series("heart_rate", 14)
    hr_daily = [r for r in hr_all if r.recorded_at >= utcnow() - timedelta(hours=24)] or hr_all[-5:]
    bp_all = _series("blood_pressure", 14)
    spo2_all = _series("spo2", 14)
    temp_all = _series("temperature", 14)
    gf_all = _series("blood_glucose_fasting", 14)
    gp_all = _series("blood_glucose_post_meal", 14)
    irregular_logs = (
        HealthRecord.query.filter_by(patient_id=patient.id, parameter_type="irregular_heartbeat")
        .order_by(HealthRecord.recorded_at.desc())
        .limit(15)
        .all()
    )

    charts = {
        "hr_daily_labels": [r.recorded_at.strftime("%H:%M") for r in hr_daily],
        "hr_daily_values": [r.value_primary for r in hr_daily],
        "hr_weekly_labels": [r.recorded_at.strftime("%b %d") for r in hr_all],
        "hr_weekly_values": [r.value_primary for r in hr_all],
        "bp_labels": [r.recorded_at.strftime("%b %d") for r in bp_all],
        "bp_sys": [r.value_primary for r in bp_all],
        "bp_dia": [r.value_secondary for r in bp_all],
        "spo2_labels": [r.recorded_at.strftime("%b %d") for r in spo2_all],
        "spo2_values": [r.value_primary for r in spo2_all],
        "temp_labels": [r.recorded_at.strftime("%b %d") for r in temp_all],
        "temp_values": [
            round((r.value_primary - 32) * 5 / 9, 1) if (r.unit or "C").upper().startswith("F") else r.value_primary
            for r in temp_all
        ],
        "glucose_fasting_labels": [r.recorded_at.strftime("%b %d") for r in gf_all],
        "glucose_fasting_values": [r.value_primary for r in gf_all],
        "glucose_post_labels": [r.recorded_at.strftime("%b %d") for r in gp_all],
        "glucose_post_values": [r.value_primary for r in gp_all],
    }

    latest = {
        "heart_rate": hr_all[-1] if hr_all else None,
        "blood_pressure": bp_all[-1] if bp_all else None,
        "spo2": spo2_all[-1] if spo2_all else None,
        "temperature": temp_all[-1] if temp_all else None,
        "glucose_fasting": gf_all[-1] if gf_all else None,
        "glucose_post": gp_all[-1] if gp_all else None,
    }

    log_access(
        user=current_user,
        action="view_patient_health",
        resource=f"patient:{patient.id}",
        status="allowed",
        patient_id=patient.id,
    )
    emergencies = (
        EmergencyAlert.query.filter_by(patient_id=patient.id)
        .order_by(EmergencyAlert.created_at.desc())
        .limit(10)
        .all()
    )

    return render_template(
        "health.html",
        patient=patient,
        accessible_patients=accessible_patients,
        records=all_records,
        latest=latest,
        irregular_logs=irregular_logs,
        emergencies=emergencies,
        charts=charts,
        today_str=utcnow().strftime("%Y-%m-%d"),
        now_time_str=utcnow().strftime("%H:%M"),
    )
