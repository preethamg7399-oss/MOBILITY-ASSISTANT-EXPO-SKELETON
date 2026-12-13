from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from app.models import Device, DeviceReading, DeviceEvent
from app.services.auth_service import resolve_active_patient, get_accessible_patients, can_access_patient
from app.services.device_service import (
    SENSOR_INVENTORY,
    get_latest_device_snapshot,
    generate_simulated_telemetry,
)
from app.services.alert_service import evaluate_device_alerts
from app.services.calleton_service import evaluate_device_health_and_faults, validate_and_process_vital
from app.extensions import db

devices_bp = Blueprint("devices", __name__)


@devices_bp.route("/devices", methods=["GET", "POST"])
@login_required
def index():
    patient = resolve_active_patient(current_user)
    accessible_patients = get_accessible_patients(current_user)

    if current_user.role in ("admin", "doctor", "caregiver"):
        accessible_pids = {p.id for p in accessible_patients}
        all_devices = (
            Device.query.order_by(Device.device_uid.asc()).all()
            if current_user.role == "admin"
            else Device.query.filter(
                (Device.patient_id.in_(accessible_pids)) | (Device.patient_id.is_(None))
            )
            .order_by(Device.device_uid.asc())
            .all()
        )
    else:
        all_devices = Device.query.filter_by(patient_id=patient.id).all() if patient else []

    requested_uid = request.args.get("device_uid") or request.form.get("device_uid")
    device = None
    if requested_uid:
        candidate = Device.query.filter_by(device_uid=requested_uid.upper()).first()
        if candidate and (
            current_user.role == "admin"
            or (candidate.patient_id is None and current_user.role in ("doctor", "caregiver"))
            or (candidate.patient_id and can_access_patient(current_user, candidate.patient_id))
        ):
            device = candidate
    if not device:
        device = Device.query.filter_by(patient_id=patient.id).first() if patient else None
    if not device and all_devices:
        device = all_devices[0]

    if request.method == "POST":
        action = request.form.get("action")
        if device and device.patient_id and not can_access_patient(current_user, device.patient_id):
            flash("Unauthorized action.", "danger")
            return redirect(url_for("devices.index")), 403

        if action == "simulate_sync" and device:
            generate_simulated_telemetry(device)
            evaluate_device_alerts(device)
            db.session.commit()
            flash("Simulated telemetry snapshot refreshed.", "info")
        elif action == "simulate_fault" and device:
            fault_type = request.form.get("fault_type", "low_battery")
            if fault_type == "low_battery":
                evaluate_device_health_and_faults(device, battery_pct=14.0, charging_status="Low Battery Warning", is_simulated=True)
                flash("Simulated low battery fault logged and queued in WINS (P1).", "warning")
            elif fault_type == "over_temperature":
                evaluate_device_health_and_faults(device, temperature_c=52.5, is_simulated=True)
                flash("Simulated over-temperature emergency logged and queued in WINS (P0).", "danger")
            elif fault_type == "motor_fault":
                evaluate_device_health_and_faults(device, motor_status="Left Knee Motor Fault (Simulated)", vibration_level=3.1, is_simulated=True)
                flash("Simulated motor fault & excessive vibration logged and queued in WINS (P0).", "danger")
            elif fault_type == "sensor_disconnect" and device.patient:
                validate_and_process_vital(device.patient, "spo2", None, device=device, is_simulated=True)
                flash("Simulated SpO2 sensor disconnect fault logged and queued in WINS (P1).", "warning")
            elif fault_type == "reset_normal":
                device.fault_status = "Normal"
                device.motor_status = "Standby (Monitoring Only)"
                device.temperature_c = 35.8
                device.vibration_level = 0.18
                device.battery_percentage = 84.0
                device.charging_status = "Discharging (In Use)"
                device.sensor_status = "All Sensors Nominal"
                DeviceEvent.query.filter_by(device_id=device.id, resolved=False).update({"resolved": True})
                db.session.commit()
                flash("Device fault status reset to Normal.", "success")

        return redirect(url_for("devices.index", device_uid=device.device_uid if device else None))

    snapshot = get_latest_device_snapshot(device) if device else {}
    recent_readings = (
        DeviceReading.query.filter_by(device_id=device.id)
        .order_by(DeviceReading.recorded_at.desc())
        .limit(25)
        .all()
        if device
        else []
    )
    device_events = (
        DeviceEvent.query.filter_by(device_id=device.id)
        .order_by(DeviceEvent.created_at.desc())
        .limit(15)
        .all()
        if device
        else []
    )

    return render_template(
        "devices.html",
        patient=patient,
        accessible_patients=accessible_patients,
        all_devices=all_devices,
        device=device,
        snapshot=snapshot,
        sensor_inventory=SENSOR_INVENTORY,
        recent_readings=recent_readings,
        device_events=device_events,
    )
