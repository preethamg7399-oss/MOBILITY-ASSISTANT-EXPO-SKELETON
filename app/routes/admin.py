from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from app.extensions import db
from app.models import User, Patient, Device, HealthRecord, ActivityRecord, Notification
from app.services.auth_service import role_required, resolve_active_patient, get_accessible_patients

admin_bp = Blueprint("admin", __name__)


@admin_bp.route("/admin", methods=["GET", "POST"])
@login_required
@role_required("admin")
def index():
    patient = resolve_active_patient(current_user)
    accessible_patients = get_accessible_patients(current_user)

    if request.method == "POST":
        action = request.form.get("action")
        if action == "toggle_user":
            uid = request.form.get("user_id", type=int)
            user = User.query.get_or_404(uid)
            if user.id == current_user.id:
                flash("You cannot deactivate your own admin account.", "warning")
            else:
                user.is_active_account = not user.is_active_account
                db.session.commit()
                flash(f"Account status updated for {user.email}.", "success")

        elif action == "assign_caregiver":
            cg_id = request.form.get("caregiver_id", type=int)
            pat_id = request.form.get("patient_id", type=int)
            cg = User.query.filter_by(id=cg_id, role="caregiver").first()
            pat = Patient.query.get(pat_id)
            if cg and pat:
                if pat not in cg.assigned_patients:
                    cg.assigned_patients.append(pat)
                    db.session.commit()
                    flash(f"Assigned {cg.full_name} to {pat.user.full_name}.", "success")
                else:
                    flash("Caregiver is already assigned to this patient.", "info")

        elif action == "register_device":
            device_uid = (request.form.get("device_uid") or "").strip().upper()
            name = (request.form.get("name") or "AUTO EXPO CALLETON EXOSKELETON").strip()
            pat_id = request.form.get("patient_id", type=int)
            if not device_uid:
                flash("Device UID is required (e.g., EXO-002).", "danger")
            elif Device.query.filter_by(device_uid=device_uid).first():
                flash(f"Device {device_uid} already exists.", "warning")
            else:
                raw_key, key_hash, key_prefix = Device.generate_credentials()
                dev = Device(
                    device_uid=device_uid,
                    device_code=Device.generate_next_device_code(),
                    name=name,
                    patient_id=pat_id or None,
                    api_key_hash=key_hash,
                    api_key_prefix=key_prefix,
                    connection_status="offline",
                    is_simulated_mode=False,
                )
                db.session.add(dev)
                db.session.commit()
                flash(
                    f"Device {device_uid} registered! Copy its ESP32 API Key now (shown once): {raw_key}",
                    "success",
                )

        elif action == "rotate_device_key":
            dev_id = request.form.get("device_id", type=int)
            dev = Device.query.get_or_404(dev_id)
            raw_key, key_hash, key_prefix = Device.generate_credentials()
            dev.api_key_hash = key_hash
            dev.api_key_prefix = key_prefix
            db.session.commit()
            flash(f"New API key for {dev.device_uid} (shown once): {raw_key}", "success")

        return redirect(url_for("admin.index"))

    users = User.query.order_by(User.created_at.desc()).all()
    patients = Patient.query.all()
    caregivers = User.query.filter_by(role="caregiver").all()
    devices = Device.query.order_by(Device.created_at.desc()).all()
    system_stats = {
        "users": User.query.count(),
        "patients": Patient.query.count(),
        "devices": Device.query.count(),
        "health_records": HealthRecord.query.count(),
        "activity_records": ActivityRecord.query.count(),
        "notifications": Notification.query.count(),
    }

    return render_template(
        "admin.html",
        patient=patient,
        accessible_patients=accessible_patients,
        users=users,
        patients=patients,
        caregivers=caregivers,
        devices=devices,
        system_stats=system_stats,
    )
