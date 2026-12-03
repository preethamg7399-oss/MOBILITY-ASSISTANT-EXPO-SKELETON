from datetime import datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from app.extensions import db
from app.models import InjuryRecord, utcnow
from app.services.auth_service import resolve_active_patient, get_accessible_patients, can_access_patient

injuries_bp = Blueprint("injuries", __name__)


@injuries_bp.route("/injuries", methods=["GET", "POST"])
@login_required
def index():
    patient = resolve_active_patient(current_user)
    accessible_patients = get_accessible_patients(current_user)
    if not patient:
        return render_template("injuries.html", patient=None, accessible_patients=accessible_patients)

    if request.method == "POST":
        action = request.form.get("action", "add")
        if action == "add":
            title = (request.form.get("title") or "").strip()
            date_str = request.form.get("injury_date")
            description = (request.form.get("description") or "").strip()
            if not title or not date_str or not description:
                flash("Injury title, date, and description are required.", "danger")
                return redirect(url_for("injuries.index"))

            rec = InjuryRecord(
                patient_id=patient.id,
                created_by_user_id=current_user.id,
                title=title,
                injury_date=datetime.strptime(date_str, "%Y-%m-%d").date(),
                description=description,
                treatment_info=(request.form.get("treatment_info") or "").strip(),
                doctor_instructions=(request.form.get("doctor_instructions") or "").strip(),
                medical_history=(request.form.get("medical_history") or "").strip(),
                recovery_notes=(request.form.get("recovery_notes") or "").strip(),
                follow_up_info=(request.form.get("follow_up_info") or "").strip(),
            )
            db.session.add(rec)
            db.session.commit()
            flash("Medical / injury record added.", "success")
            return redirect(url_for("injuries.index"))

        elif action == "edit":
            rec_id = request.form.get("record_id", type=int)
            rec = InjuryRecord.query.get_or_404(rec_id)
            if not can_access_patient(current_user, rec.patient_id):
                flash("Unauthorized action.", "danger")
                return redirect(url_for("injuries.index")), 403
            rec.title = (request.form.get("title") or rec.title).strip()
            rec.description = (request.form.get("description") or rec.description).strip()
            rec.treatment_info = (request.form.get("treatment_info") or "").strip()
            rec.doctor_instructions = (request.form.get("doctor_instructions") or "").strip()
            rec.recovery_notes = (request.form.get("recovery_notes") or "").strip()
            rec.follow_up_info = (request.form.get("follow_up_info") or "").strip()
            db.session.commit()
            flash("Medical record updated.", "success")
            return redirect(url_for("injuries.index"))

    records = (
        InjuryRecord.query.filter_by(patient_id=patient.id)
        .order_by(InjuryRecord.injury_date.desc(), InjuryRecord.created_at.desc())
        .all()
    )

    return render_template(
        "injuries.html",
        patient=patient,
        accessible_patients=accessible_patients,
        records=records,
        today_str=utcnow().strftime("%Y-%m-%d"),
    )
