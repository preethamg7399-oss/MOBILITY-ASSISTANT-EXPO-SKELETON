from datetime import datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from app.extensions import db
from app.models import Medicine, MedicineSchedule, utcnow
from app.services.auth_service import resolve_active_patient, get_accessible_patients, can_access_patient
from app.services.reminder_service import sync_patient_reminders, ensure_schedules_for_medicine

medicines_bp = Blueprint("medicines", __name__)


@medicines_bp.route("/medicines", methods=["GET", "POST"])
@login_required
def index():
    patient = resolve_active_patient(current_user)
    accessible_patients = get_accessible_patients(current_user)
    if not patient:
        return render_template("medicines.html", patient=None, accessible_patients=accessible_patients)

    if request.method == "POST":
        action = request.form.get("action", "add")

        if action == "add":
            name = (request.form.get("name") or "").strip()
            dosage = (request.form.get("dosage") or "").strip()
            frequency = (request.form.get("frequency") or "Once daily").strip()
            scheduled_time = (request.form.get("scheduled_time") or "08:00").strip()
            start_str = request.form.get("start_date")
            end_str = request.form.get("end_date")

            if not name or not dosage or not start_str:
                flash("Medicine name, dosage, and start date are required.", "danger")
                return redirect(url_for("medicines.index"))

            start_date = datetime.strptime(start_str, "%Y-%m-%d").date()
            end_date = datetime.strptime(end_str, "%Y-%m-%d").date() if end_str else None

            med = Medicine(
                patient_id=patient.id,
                created_by_user_id=current_user.id,
                name=name,
                dosage=dosage,
                frequency=frequency,
                scheduled_time=scheduled_time,
                start_date=start_date,
                end_date=end_date,
                instructions=(request.form.get("instructions") or "").strip(),
                food_instructions=(request.form.get("food_instructions") or "As directed").strip(),
            )
            db.session.add(med)
            db.session.flush()
            ensure_schedules_for_medicine(med)
            db.session.commit()
            flash(f"Medicine '{med.name}' added to schedule.", "success")
            return redirect(url_for("medicines.index"))

        elif action == "edit":
            med_id = request.form.get("medicine_id", type=int)
            med = Medicine.query.get_or_404(med_id)
            if not can_access_patient(current_user, med.patient_id):
                flash("Unauthorized action.", "danger")
                return redirect(url_for("medicines.index")), 403
            med.name = (request.form.get("name") or med.name).strip()
            med.dosage = (request.form.get("dosage") or med.dosage).strip()
            med.frequency = (request.form.get("frequency") or med.frequency).strip()
            med.scheduled_time = (request.form.get("scheduled_time") or med.scheduled_time).strip()
            med.instructions = (request.form.get("instructions") or "").strip()
            med.food_instructions = (request.form.get("food_instructions") or "").strip()
            db.session.commit()
            flash(f"Medicine '{med.name}' updated.", "success")
            return redirect(url_for("medicines.index"))

        elif action == "delete":
            med_id = request.form.get("medicine_id", type=int)
            med = Medicine.query.get_or_404(med_id)
            if not can_access_patient(current_user, med.patient_id):
                flash("Unauthorized action.", "danger")
                return redirect(url_for("medicines.index")), 403
            db.session.delete(med)
            db.session.commit()
            flash("Medicine removed.", "info")
            return redirect(url_for("medicines.index"))

        elif action == "update_status":
            sched_id = request.form.get("schedule_id", type=int)
            new_status = request.form.get("status")
            sched = MedicineSchedule.query.get_or_404(sched_id)
            if not can_access_patient(current_user, sched.patient_id):
                flash("Unauthorized action.", "danger")
                return redirect(url_for("medicines.index")), 403
            if new_status in MedicineSchedule.VALID_STATUSES:
                sched.status = new_status
                sched.taken_at = utcnow() if new_status == "taken" else None
                db.session.commit()
                flash(f"Medicine schedule marked as {new_status}.", "success")
            return redirect(url_for("medicines.index"))

    sync_data = sync_patient_reminders(patient)
    medicines = Medicine.query.filter_by(patient_id=patient.id).order_by(Medicine.created_at.desc()).all()

    return render_template(
        "medicines.html",
        patient=patient,
        accessible_patients=accessible_patients,
        medicines=medicines,
        schedules=sync_data["schedules"],
        due_reminders=sync_data["due_reminders"],
        today_str=utcnow().strftime("%Y-%m-%d"),
    )
