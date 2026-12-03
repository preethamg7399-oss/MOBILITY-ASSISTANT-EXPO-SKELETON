from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from app.models import Device, DeviceReading
from app.services.auth_service import resolve_active_patient, get_accessible_patients, can_access_patient
from app.services.device_service import (
    SENSOR_INVENTORY,
    get_latest_device_snapshot,
    generate_simulated_telemetry,
)
from app.services.alert_service import evaluate_device_alerts
from app.extensions import db

devices_bp = Blueprint("devices", __name__)


@devices_bp.route("/devices", methods=["GET", "POST"])
@login_required
def index():
    patient = resolve_active_patient(current_user)
    accessible_patients = get_accessible_patients(current_user)

    device = None
    if patient:
        device = Device.query.filter_by(patient_id=patient.id).first()
    elif current_user.role == "admin":
        device = Device.query.first()

    if request.method == "POST":
        action = request.form.get("action")
        if action == "simulate_sync" and device:
            if device.patient_id and not can_access_patient(current_user, device.patient_id):
                flash("Unauthorized action.", "danger")
                return redirect(url_for("devices.index")), 403
            generate_simulated_telemetry(device)
            evaluate_device_alerts(device)
            db.session.commit()
            flash("Simulated 18-sensor telemetry snapshot refreshed (Demo Mode).", "info")
            return redirect(url_for("devices.index"))

    snapshot = get_latest_device_snapshot(device) if device else {}
    recent_readings = (
        DeviceReading.query.filter_by(device_id=device.id)
        .order_by(DeviceReading.recorded_at.desc())
        .limit(25)
        .all()
        if device
        else []
    )

    return render_template(
        "devices.html",
        patient=patient,
        accessible_patients=accessible_patients,
        device=device,
        snapshot=snapshot,
        sensor_inventory=SENSOR_INVENTORY,
        recent_readings=recent_readings,
    )
