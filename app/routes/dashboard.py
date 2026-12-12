from datetime import datetime, time, timedelta
from flask import Blueprint, render_template, redirect, url_for, flash
from flask_login import login_required, current_user
from app.extensions import db
from app.forms import ProfileForm
from app.models import (
    HealthRecord,
    MedicineSchedule,
    Appointment,
    Device,
    Notification,
    Patient,
    EmergencyAlert,
    TransmissionQueueItem,
    NetworkEvent,
    utcnow,
)
from app.services.auth_service import resolve_active_patient, get_accessible_patients
from app.services.activity_service import summarize_patient_activity
from app.services.reminder_service import sync_patient_reminders
from app.services.privops_service import log_access

dashboard_bp = Blueprint("dashboard", __name__)


def _latest_vital(patient_id: int, param_type: str):
    return (
        HealthRecord.query.filter_by(patient_id=patient_id, parameter_type=param_type)
        .order_by(HealthRecord.recorded_at.desc())
        .first()
    )


@dashboard_bp.route("/dashboard")
@login_required
def index():
    patient = resolve_active_patient(current_user)
    accessible_patients = get_accessible_patients(current_user)

    if not patient:
        all_devices = Device.query.all()
        connected_cnt = sum(1 for d in all_devices if d.connection_status == "online")
        calleton_stats = {
            "total_patients": Patient.query.count(),
            "total_devices": len(all_devices),
            "connected_devices": connected_cnt,
            "offline_devices": len(all_devices) - connected_cnt,
            "active_emergencies": EmergencyAlert.query.filter_by(remote_delivery_status="pending").count(),
            "pending_records": TransmissionQueueItem.query.filter(TransmissionQueueItem.status != "acknowledged").count(),
            "recent_network_events": NetworkEvent.query.order_by(NetworkEvent.created_at.desc()).limit(5).all(),
        }
        return render_template(
            "dashboard.html",
            patient=None,
            accessible_patients=accessible_patients,
            calleton_stats=calleton_stats,
            vitals={},
            activity_summary=None,
            medicine_summary={},
            device=None,
            notifications=[],
            upcoming_appointments=[],
            chart_data={},
        )

    sync_data = sync_patient_reminders(patient)
    today_schedules = sync_data["schedules"]

    vitals = {
        "heart_rate": _latest_vital(patient.id, "heart_rate"),
        "blood_pressure": _latest_vital(patient.id, "blood_pressure"),
        "spo2": _latest_vital(patient.id, "spo2"),
        "temperature": _latest_vital(patient.id, "temperature"),
        "glucose_fasting": _latest_vital(patient.id, "blood_glucose_fasting"),
        "glucose_post": _latest_vital(patient.id, "blood_glucose_post_meal"),
    }

    activity_summary = summarize_patient_activity(patient.id)

    taken_count = sum(1 for s in today_schedules if s.status == "taken")
    missed_count = sum(1 for s in today_schedules if s.status == "missed")
    upcoming_meds = [s for s in today_schedules if s.status in ("upcoming", "due")]

    medicine_summary = {
        "total": len(today_schedules),
        "taken": taken_count,
        "missed": missed_count,
        "upcoming": len(upcoming_meds),
        "next_due": upcoming_meds[0] if upcoming_meds else None,
        "schedules": today_schedules,
    }

    device = Device.query.filter_by(patient_id=patient.id).first()

    notifications = (
        Notification.query.filter_by(user_id=current_user.id)
        .order_by(Notification.created_at.desc())
        .limit(6)
        .all()
    )

    upcoming_appointments = (
        Appointment.query.filter(
            Appointment.patient_id == patient.id,
            Appointment.status == "upcoming",
            Appointment.appointment_date >= utcnow().date(),
        )
        .order_by(Appointment.appointment_date.asc(), Appointment.appointment_time.asc())
        .limit(3)
        .all()
    )

    # Chart series for last 7 entries of HR, BP, SpO2
    hr_records = (
        HealthRecord.query.filter_by(patient_id=patient.id, parameter_type="heart_rate")
        .order_by(HealthRecord.recorded_at.desc())
        .limit(7)
        .all()
    )[::-1]
    bp_records = (
        HealthRecord.query.filter_by(patient_id=patient.id, parameter_type="blood_pressure")
        .order_by(HealthRecord.recorded_at.desc())
        .limit(7)
        .all()
    )[::-1]
    spo2_records = (
        HealthRecord.query.filter_by(patient_id=patient.id, parameter_type="spo2")
        .order_by(HealthRecord.recorded_at.desc())
        .limit(7)
        .all()
    )[::-1]

    chart_data = {
        "hr_labels": [r.recorded_at.strftime("%b %d %H:%M") for r in hr_records],
        "hr_values": [r.value_primary for r in hr_records],
        "bp_labels": [r.recorded_at.strftime("%b %d") for r in bp_records],
        "bp_sys": [r.value_primary for r in bp_records],
        "bp_dia": [r.value_secondary for r in bp_records],
        "spo2_labels": [r.recorded_at.strftime("%b %d") for r in spo2_records],
        "spo2_values": [r.value_primary for r in spo2_records],
        "activity_labels": activity_summary["weekly"]["labels"],
        "activity_steps": activity_summary["weekly"]["steps_series"],
    }

    all_devices = Device.query.all()
    connected_cnt = sum(1 for d in all_devices if d.connection_status == "online")
    calleton_stats = {
        "total_patients": Patient.query.count(),
        "total_devices": len(all_devices),
        "connected_devices": connected_cnt,
        "offline_devices": len(all_devices) - connected_cnt,
        "active_emergencies": EmergencyAlert.query.filter_by(remote_delivery_status="pending").count(),
        "pending_records": TransmissionQueueItem.query.filter(TransmissionQueueItem.status != "acknowledged").count(),
        "recent_network_events": NetworkEvent.query.order_by(NetworkEvent.created_at.desc()).limit(5).all(),
    }

    log_access(
        user=current_user,
        action="view_dashboard",
        resource=f"patient:{patient.id}",
        status="allowed",
        patient_id=patient.id,
    )

    return render_template(
        "dashboard.html",
        patient=patient,
        accessible_patients=accessible_patients,
        calleton_stats=calleton_stats,
        vitals=vitals,
        activity_summary=activity_summary,
        medicine_summary=medicine_summary,
        device=device,
        notifications=notifications,
        upcoming_appointments=upcoming_appointments,
        chart_data=chart_data,
    )


@dashboard_bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    patient = resolve_active_patient(current_user)
    accessible_patients = get_accessible_patients(current_user)
    form = ProfileForm(
        full_name=current_user.full_name,
        phone_number=current_user.phone_number,
        emergency_contact=current_user.emergency_contact,
        blood_group=patient.blood_group if patient else "",
        height_cm=patient.height_cm if patient else None,
        weight_kg=patient.weight_kg if patient else None,
        mobility_level=patient.mobility_level if patient else "",
        primary_condition=patient.primary_condition if patient else "",
        physician_name=patient.physician_name if patient else "",
        physician_contact=patient.physician_contact if patient else "",
    )

    if form.validate_on_submit():
        current_user.full_name = form.full_name.data.strip()
        current_user.phone_number = (form.phone_number.data or "").strip()
        current_user.emergency_contact = (form.emergency_contact.data or "").strip()

        if patient and (current_user.role == "patient" or current_user.role in ("caregiver", "admin")):
            patient.blood_group = (form.blood_group.data or "").strip()
            patient.height_cm = form.height_cm.data
            patient.weight_kg = form.weight_kg.data
            patient.mobility_level = (form.mobility_level.data or "").strip()
            patient.primary_condition = (form.primary_condition.data or "").strip()
            patient.physician_name = (form.physician_name.data or "").strip()
            patient.physician_contact = (form.physician_contact.data or "").strip()

        db.session.commit()
        flash("Profile updated successfully.", "success")
        return redirect(url_for("dashboard.profile"))

    return render_template(
        "profile.html",
        form=form,
        patient=patient,
        accessible_patients=accessible_patients,
    )
