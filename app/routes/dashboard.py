from datetime import datetime, time, timedelta
from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import login_required, current_user, login_user
from app.extensions import db
from app.forms import ProfileForm, ChangeEmailForm, ChangePasswordForm, validate_password_strength
from app.models import (
    User,
    HealthRecord,
    MedicineSchedule,
    Appointment,
    Device,
    Notification,
    Patient,
    EmergencyAlert,
    TransmissionQueueItem,
    DeliveryAcknowledgement,
    AccessLog,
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


def _build_calleton_dashboard_stats():
    all_devices = Device.query.all()
    connected_cnt = sum(1 for d in all_devices if d.connection_status == "online")
    ble_dev = next((d for d in all_devices if d.connection_type == "bluetooth"), all_devices[0] if all_devices else None)
    pending_items = TransmissionQueueItem.query.filter(TransmissionQueueItem.status != "acknowledged").all()
    prio_summary = {f"P{r}": sum(1 for i in pending_items if i.priority_rank == r) for r in range(5)}
    last_ack = DeliveryAcknowledgement.query.order_by(DeliveryAcknowledgement.server_received_at.desc()).first()
    return {
        "total_patients": Patient.query.count(),
        "total_devices": len(all_devices),
        "connected_devices": connected_cnt,
        "offline_devices": len(all_devices) - connected_cnt,
        "active_emergencies": EmergencyAlert.query.filter_by(remote_delivery_status="pending").count(),
        "pending_records": len(pending_items),
        "acked_records": TransmissionQueueItem.query.filter_by(status="acknowledged").count(),
        "prio_summary": prio_summary,
        "last_ack_time": last_ack.server_received_at.strftime("%Y-%m-%d %H:%M UTC") if last_ack else "None yet",
        "bluetooth_device_code": (ble_dev.device_code or f"CAL-DEV-{2000 + ble_dev.id}") if ble_dev else None,
        "bluetooth_device_name": ble_dev.bluetooth_device_name if ble_dev else None,
        "bluetooth_type": ble_dev.connection_type if ble_dev else "none",
        "privops_audit_count": AccessLog.query.count(),
        "privops_denied_count": AccessLog.query.filter_by(status="denied").count(),
        "recent_network_events": NetworkEvent.query.order_by(NetworkEvent.created_at.desc()).limit(5).all(),
    }


@dashboard_bp.route("/dashboard")
@login_required
def index():
    patient = resolve_active_patient(current_user)
    accessible_patients = get_accessible_patients(current_user)

    if not patient:
        calleton_stats = _build_calleton_dashboard_stats()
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

    calleton_stats = _build_calleton_dashboard_stats()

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
    security_action = request.form.get("security_action") if request.method == "POST" else None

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
    email_form = ChangeEmailForm(prefix="email")
    pw_form = ChangePasswordForm(prefix="pw")

    if request.method == "POST" and security_action == "change_email":
        if not email_form.validate_on_submit():
            flash("Please provide a valid new email address and your current password.", "danger")
            return (
                render_template(
                    "profile.html",
                    form=form,
                    email_form=email_form,
                    pw_form=pw_form,
                    patient=patient,
                    accessible_patients=accessible_patients,
                ),
                400,
            )

        if not current_user.check_password(email_form.current_password.data):
            log_access(current_user, "change_email_denied", f"user:{current_user.id}", "denied", details="Incorrect current password")
            flash("Current password is incorrect. Email was not changed.", "danger")
            return (
                render_template(
                    "profile.html",
                    form=form,
                    email_form=email_form,
                    pw_form=pw_form,
                    patient=patient,
                    accessible_patients=accessible_patients,
                ),
                400,
            )

        new_email = email_form.new_email.data.strip().lower()
        if new_email == current_user.email.lower():
            flash("The new email matches your current email address.", "warning")
            return (
                render_template(
                    "profile.html",
                    form=form,
                    email_form=email_form,
                    pw_form=pw_form,
                    patient=patient,
                    accessible_patients=accessible_patients,
                ),
                400,
            )

        duplicate = User.query.filter(User.email == new_email, User.id != current_user.id).first()
        if duplicate:
            log_access(current_user, "change_email_duplicate", f"user:{current_user.id}", "denied", details="Duplicate email rejected")
            flash("That email address is already registered to another account.", "danger")
            return (
                render_template(
                    "profile.html",
                    form=form,
                    email_form=email_form,
                    pw_form=pw_form,
                    patient=patient,
                    accessible_patients=accessible_patients,
                ),
                400,
            )

        user_obj = db.session.get(User, current_user.id)
        user_obj.email = new_email
        db.session.commit()
        login_user(user_obj)
        log_access(user_obj, "change_email", f"user:{user_obj.id}", "allowed", details=f"Updated login email to {new_email}")
        flash(f"Login email updated to {new_email}. Please use it on your next sign-in.", "success")
        return redirect(url_for("dashboard.profile"))

    if request.method == "POST" and security_action == "change_password":
        if not pw_form.validate_on_submit():
            flash("Password update failed. Ensure new passwords match and all fields are valid.", "danger")
            return (
                render_template(
                    "profile.html",
                    form=form,
                    email_form=email_form,
                    pw_form=pw_form,
                    patient=patient,
                    accessible_patients=accessible_patients,
                ),
                400,
            )

        if not current_user.check_password(pw_form.current_password.data):
            log_access(current_user, "change_password_denied", f"user:{current_user.id}", "denied", details="Incorrect current password")
            flash("Current password is incorrect. Password was not changed.", "danger")
            return (
                render_template(
                    "profile.html",
                    form=form,
                    email_form=email_form,
                    pw_form=pw_form,
                    patient=patient,
                    accessible_patients=accessible_patients,
                ),
                400,
            )

        strength_err = validate_password_strength(pw_form.new_password.data)
        if strength_err:
            flash(strength_err, "danger")
            return (
                render_template(
                    "profile.html",
                    form=form,
                    email_form=email_form,
                    pw_form=pw_form,
                    patient=patient,
                    accessible_patients=accessible_patients,
                ),
                400,
            )

        user_obj = db.session.get(User, current_user.id)
        user_obj.set_password(pw_form.new_password.data)
        db.session.commit()
        login_user(user_obj)
        log_access(user_obj, "change_password", f"user:{user_obj.id}", "allowed", details="Password rotated by account owner")
        flash("Password updated securely. Your new password is now active.", "success")
        return redirect(url_for("dashboard.profile"))

    if request.method == "POST" and form.validate_on_submit():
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
        email_form=email_form,
        pw_form=pw_form,
        patient=patient,
        accessible_patients=accessible_patients,
    )
