from datetime import datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from app.extensions import db
from app.models import Appointment, utcnow
from app.services.auth_service import resolve_active_patient, get_accessible_patients, can_access_patient

appointments_bp = Blueprint("appointments", __name__)


@appointments_bp.route("/appointments", methods=["GET", "POST"])
@login_required
def index():
    patient = resolve_active_patient(current_user)
    accessible_patients = get_accessible_patients(current_user)
    if not patient:
        return render_template("appointments.html", patient=None, accessible_patients=accessible_patients)

    if request.method == "POST":
        action = request.form.get("action", "add")
        if action == "add":
            doctor_name = (request.form.get("doctor_name") or "").strip()
            date_str = request.form.get("appointment_date")
            time_str = request.form.get("appointment_time")
            hospital = (request.form.get("hospital_or_clinic") or "").strip()

            if not doctor_name or not date_str or not time_str or not hospital:
                flash("Doctor name, date, time, and hospital/clinic are required.", "danger")
                return redirect(url_for("appointments.index"))

            appt = Appointment(
                patient_id=patient.id,
                created_by_user_id=current_user.id,
                doctor_name=doctor_name,
                appointment_date=datetime.strptime(date_str, "%Y-%m-%d").date(),
                appointment_time=datetime.strptime(time_str, "%H:%M").time(),
                hospital_or_clinic=hospital,
                notes=(request.form.get("notes") or "").strip(),
                status="upcoming",
            )
            db.session.add(appt)
            db.session.commit()
            flash("Appointment scheduled successfully.", "success")
            return redirect(url_for("appointments.index"))

        elif action == "update_status":
            appt_id = request.form.get("appointment_id", type=int)
            new_status = request.form.get("status")
            appt = Appointment.query.get_or_404(appt_id)
            if not can_access_patient(current_user, appt.patient_id):
                flash("Unauthorized action.", "danger")
                return redirect(url_for("appointments.index")), 403
            if new_status in Appointment.VALID_STATUSES:
                appt.status = new_status
                db.session.commit()
                flash(f"Appointment marked as {new_status}.", "info")
            return redirect(url_for("appointments.index"))

    all_appts = (
        Appointment.query.filter_by(patient_id=patient.id)
        .order_by(Appointment.appointment_date.asc(), Appointment.appointment_time.asc())
        .all()
    )
    upcoming = [a for a in all_appts if a.status == "upcoming"]
    completed = [a for a in all_appts if a.status == "completed"]
    cancelled = [a for a in all_appts if a.status == "cancelled"]

    return render_template(
        "appointments.html",
        patient=patient,
        accessible_patients=accessible_patients,
        upcoming=upcoming,
        completed=completed,
        cancelled=cancelled,
        today_str=utcnow().strftime("%Y-%m-%d"),
    )
