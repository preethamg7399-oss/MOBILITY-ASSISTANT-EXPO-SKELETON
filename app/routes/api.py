import json
from datetime import datetime
from functools import wraps
from flask import Blueprint, request, jsonify
from flask_login import login_user, logout_user, current_user
from app.extensions import db, csrf
from app.models import (
    User,
    Patient,
    HealthRecord,
    Medicine,
    MedicineSchedule,
    InjuryRecord,
    Appointment,
    ActivityRecord,
    Device,
    DeviceReading,
    Notification,
    TransmissionQueueItem,
    DeliveryAcknowledgement,
    AccessLog,
    EmergencyAlert,
    utcnow,
)
from app.services.auth_service import can_access_patient, resolve_active_patient
from app.services.alert_service import (
    evaluate_health_record_alerts,
    evaluate_activity_alerts,
    evaluate_device_alerts,
)
from app.services.reminder_service import ensure_schedules_for_medicine, sync_patient_reminders
from app.services.device_service import validate_esp32_reading
from app.services.privops_service import log_access, validate_device_message
from app.services.calleton_service import trigger_local_emergency, validate_and_process_vital
from app.wins.storage import enqueue_record
from app.wins.engine import WinsEngine, WinsServerReceiver
from app.wins.simulator import NetworkSimulator
from app.wins.benchmark import run_comparison_benchmark

api_bp = Blueprint("api", __name__, url_prefix="/api")
csrf.exempt(api_bp)


def api_login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return jsonify({"error": "Authentication required."}), 401
        return fn(*args, **kwargs)

    return wrapper


def _resolve_target_patient(requested_id=None):
    """Resolve and authorize patient access for API requests."""
    if requested_id is not None:
        try:
            pid = int(requested_id)
        except (TypeError, ValueError):
            return None, (jsonify({"error": "Invalid patient_id."}), 400)
        if not can_access_patient(current_user, pid):
            log_access(
                user=current_user,
                action="unauthorized_patient_access",
                resource=request.path,
                status="denied",
                patient_id=pid,
                details=f"Role {current_user.role} blocked from patient {pid}",
            )
            return None, (jsonify({"error": "Forbidden: cannot access this patient's private data."}), 403)
        patient = db.session.get(Patient, pid)
        if not patient:
            return None, (jsonify({"error": "Patient not found."}), 404)
        return patient, None

    patient = resolve_active_patient(current_user)
    if not patient:
        return None, (jsonify({"error": "No accessible patient profile found."}), 404)
    return patient, None


def _parse_iso_dt(value: str | None) -> datetime:
    if not value:
        return utcnow()
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt.replace(tzinfo=None)


# -------------------- AUTHENTICATION --------------------

@api_bp.route("/register", methods=["POST"])
def api_register():
    data = request.get_json(silent=True) or {}
    full_name = (data.get("full_name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    role = data.get("role") or "patient"

    if not full_name or not email or len(password) < 8:
        return jsonify({"error": "full_name, valid email, and password (min 8 chars) are required."}), 400
    if role not in User.VALID_ROLES:
        return jsonify({"error": f"Invalid role. Allowed: {User.VALID_ROLES}"}), 400
    if User.query.filter_by(email=email).first():
        return jsonify({"error": "Email is already registered."}), 409

    dob = None
    if data.get("date_of_birth"):
        try:
            dob = datetime.strptime(data["date_of_birth"], "%Y-%m-%d").date()
        except ValueError:
            return jsonify({"error": "date_of_birth must be YYYY-MM-DD."}), 400

    user = User(
        full_name=full_name,
        email=email,
        role=role,
        date_of_birth=dob,
        phone_number=(data.get("phone_number") or "").strip(),
        emergency_contact=(data.get("emergency_contact") or "").strip(),
    )
    user.set_password(password)
    db.session.add(user)
    db.session.flush()

    patient = None
    if role == "patient":
        patient = Patient(
            user_id=user.id,
            patient_code=Patient.generate_next_patient_code(),
        )
        db.session.add(patient)

    db.session.commit()
    login_user(user)
    return jsonify({
        "message": "Registered successfully.",
        "user": user.to_dict(),
        "patient_id": patient.id if patient else None,
        "patient_code": patient.patient_code if patient else None,
    }), 201


@api_bp.route("/login", methods=["POST"])
def api_login():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    user = User.query.filter_by(email=email).first()
    if not user or not user.check_password(password):
        return jsonify({"error": "Invalid credentials."}), 401
    if not user.is_active_account:
        return jsonify({"error": "Account deactivated."}), 403

    login_user(user, remember=bool(data.get("remember_me", False)))
    return jsonify({
        "message": "Login successful.",
        "user": user.to_dict(),
        "patient_id": user.patient_profile.id if user.patient_profile else None,
    }), 200


@api_bp.route("/logout", methods=["POST"])
@api_login_required
def api_logout():
    logout_user()
    return jsonify({"message": "Logged out successfully."}), 200


# -------------------- PATIENT PROFILE --------------------

@api_bp.route("/patient/profile", methods=["GET", "PUT"])
@api_login_required
def api_patient_profile():
    req_pid = request.args.get("patient_id") or (request.get_json(silent=True) or {}).get("patient_id")
    patient, err = _resolve_target_patient(req_pid)
    if err:
        return err

    if request.method == "GET":
        return jsonify({"patient": patient.to_dict()}), 200

    data = request.get_json(silent=True) or {}
    if "blood_group" in data:
        patient.blood_group = str(data["blood_group"])[:10]
    if "height_cm" in data and data["height_cm"] is not None:
        patient.height_cm = float(data["height_cm"])
    if "weight_kg" in data and data["weight_kg"] is not None:
        patient.weight_kg = float(data["weight_kg"])
    if "mobility_level" in data:
        patient.mobility_level = str(data["mobility_level"])[:60]
    if "primary_condition" in data:
        patient.primary_condition = str(data["primary_condition"])[:200]
    if "physician_name" in data:
        patient.physician_name = str(data["physician_name"])[:120]
    if "physician_contact" in data:
        patient.physician_contact = str(data["physician_contact"])[:80]
    if "alert_thresholds" in data and isinstance(data["alert_thresholds"], dict):
        patient.set_thresholds(data["alert_thresholds"])
    if "phone_number" in data and patient.user:
        patient.user.phone_number = str(data["phone_number"])[:30]
    if "emergency_contact" in data and patient.user:
        patient.user.emergency_contact = str(data["emergency_contact"])[:150]

    db.session.commit()
    return jsonify({"message": "Profile updated.", "patient": patient.to_dict()}), 200


# -------------------- HEALTH RECORDS --------------------

@api_bp.route("/health-records", methods=["GET", "POST"])
@api_login_required
def api_health_records():
    if request.method == "GET":
        patient, err = _resolve_target_patient(request.args.get("patient_id"))
        if err:
            return err
        q = HealthRecord.query.filter_by(patient_id=patient.id)
        param = request.args.get("parameter_type")
        if param in HealthRecord.VALID_PARAMETERS:
            q = q.filter_by(parameter_type=param)
        limit = min(int(request.args.get("limit", 50)), 200)
        records = q.order_by(HealthRecord.recorded_at.desc()).limit(limit).all()
        return jsonify({"records": [r.to_dict() for r in records]}), 200

    data = request.get_json(silent=True) or {}
    patient, err = _resolve_target_patient(data.get("patient_id"))
    if err:
        return err

    p_type = data.get("parameter_type")
    if p_type not in HealthRecord.VALID_PARAMETERS:
        return jsonify({"error": f"Invalid parameter_type. Allowed: {HealthRecord.VALID_PARAMETERS}"}), 400

    source = data.get("source") or ("caregiver" if current_user.role == "caregiver" else "manual")
    if source not in HealthRecord.VALID_SOURCES:
        return jsonify({"error": f"Invalid source. Allowed: {HealthRecord.VALID_SOURCES}"}), 400

    val1 = data.get("value_primary")
    val2 = data.get("value_secondary")
    if p_type != "irregular_heartbeat":
        try:
            val1 = float(val1)
        except (TypeError, ValueError):
            return jsonify({"error": "value_primary must be numeric."}), 400
        if p_type == "blood_pressure":
            try:
                val2 = float(val2)
            except (TypeError, ValueError):
                return jsonify({"error": "value_secondary (diastolic) is required for blood_pressure."}), 400

    try:
        recorded_at = _parse_iso_dt(data.get("recorded_at"))
    except ValueError:
        return jsonify({"error": "Invalid recorded_at ISO timestamp."}), 400

    rec = HealthRecord(
        patient_id=patient.id,
        recorded_by_user_id=current_user.id,
        parameter_type=p_type,
        value_primary=val1,
        value_secondary=val2,
        unit=(data.get("unit") or "").strip(),
        source=source,
        symptoms=(data.get("symptoms") or "").strip() or None,
        notes=(data.get("notes") or "").strip() or None,
        is_simulated=bool(data.get("is_simulated", source == "sensor_simulated")),
        recorded_at=recorded_at,
    )
    db.session.add(rec)
    alerts = evaluate_health_record_alerts(patient, rec)
    db.session.commit()
    return jsonify({
        "message": "Health record created.",
        "record": rec.to_dict(),
        "alerts_triggered": len(alerts),
    }), 201


# -------------------- DEVICE READINGS & ESP32 TELEMETRY --------------------

def _authenticate_esp32_device(data: dict) -> tuple[Device | None, tuple | None]:
    device_uid = request.headers.get("X-Device-ID") or data.get("device_id")
    raw_key = request.headers.get("X-Device-Key")
    if not raw_key:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            raw_key = auth_header.split(" ", 1)[1].strip()

    req_pid = None
    if data.get("patient_id") is not None:
        try:
            req_pid = int(data["patient_id"])
        except (TypeError, ValueError):
            return None, (jsonify({"error": "Invalid patient_id in payload."}), 400)

    seq_num = data.get("sequence_number")
    device, err_msg, code = validate_device_message(
        device_uid=device_uid,
        raw_key=raw_key,
        sequence_number=seq_num,
        requested_patient_id=req_pid,
    )
    if err_msg:
        return None, (jsonify({"error": err_msg}), code)
    return device, None


@api_bp.route("/device-readings", methods=["GET", "POST"])
def api_device_readings():
    if request.method == "GET":
        if not current_user.is_authenticated:
            return jsonify({"error": "Authentication required."}), 401
        patient, err = _resolve_target_patient(request.args.get("patient_id"))
        if err:
            return err
        device = Device.query.filter_by(patient_id=patient.id).first()
        if not device:
            return jsonify({"device": None, "readings": []}), 200
        limit = min(int(request.args.get("limit", 50)), 200)
        readings = (
            DeviceReading.query.filter_by(device_id=device.id)
            .order_by(DeviceReading.recorded_at.desc())
            .limit(limit)
            .all()
        )
        return jsonify({
            "device": device.to_dict(),
            "readings": [r.to_dict() for r in readings],
        }), 200

    # POST: supports ESP32 device credentials OR authenticated session user
    data = request.get_json(silent=True) or {}
    has_device_headers = bool(request.headers.get("X-Device-ID") or request.headers.get("X-Device-Key"))

    if has_device_headers or not current_user.is_authenticated:
        device, err = _authenticate_esp32_device(data)
        if err:
            return err
        is_simulated = False
        device.connection_status = "online"
        device.connection_type = "wifi"
        device.is_simulated_mode = False
    else:
        patient, err = _resolve_target_patient(data.get("patient_id"))
        if err:
            return err
        device = Device.query.filter_by(patient_id=patient.id).first()
        if not device:
            return jsonify({"error": "No device assigned to this patient."}), 404
        is_simulated = bool(data.get("is_simulated", True))

    valid, msg = validate_esp32_reading(data)
    if not valid:
        return jsonify({"error": msg}), 400

    r_type = data["reading_type"]
    sensor_name, default_unit = DeviceReading.SUPPORTED_READING_TYPES[r_type]
    recorded_at = _parse_iso_dt(data.get("recorded_at"))

    reading = DeviceReading(
        device_id=device.id,
        patient_id=device.patient_id,
        reading_type=r_type,
        sensor_name=sensor_name,
        value=float(data["value"]),
        unit=(data.get("unit") or default_unit)[:30],
        payload_json=json.dumps(data),
        is_simulated=is_simulated,
        recorded_at=recorded_at,
    )
    db.session.add(reading)

    if r_type == "battery_percentage":
        device.battery_percentage = float(data["value"])
    elif r_type == "battery_voltage":
        device.battery_voltage = float(data["value"])
    device.last_sync_at = utcnow()

    evaluate_device_alerts(device)
    db.session.commit()
    return jsonify({"message": "Device reading ingested.", "reading": reading.to_dict()}), 201


@api_bp.route("/esp32/telemetry", methods=["POST"])
def api_esp32_telemetry():
    """
    Dedicated documented ESP32 telemetry endpoint.
    Accepts either a single reading JSON object or {"readings": [...]}.
    Requires X-Device-ID and X-Device-Key headers.
    """
    data = request.get_json(silent=True) or {}
    device, err = _authenticate_esp32_device(data)
    if err:
        return err

    items = data.get("readings") if isinstance(data.get("readings"), list) else [data]
    if not items:
        return jsonify({"error": "No readings provided."}), 400

    ingested = []
    for item in items:
        if not isinstance(item, dict):
            return jsonify({"error": "Each reading entry must be a JSON object."}), 400
        if "patient_id" in item and int(item["patient_id"]) != device.patient_id:
            return jsonify({"error": "Mismatched patient_id in telemetry batch."}), 403
        valid, msg = validate_esp32_reading(item)
        if not valid:
            return jsonify({"error": msg}), 400

        r_type = item["reading_type"]
        sensor_name, default_unit = DeviceReading.SUPPORTED_READING_TYPES[r_type]
        reading = DeviceReading(
            device_id=device.id,
            patient_id=device.patient_id,
            reading_type=r_type,
            sensor_name=sensor_name,
            value=float(item["value"]),
            unit=(item.get("unit") or default_unit)[:30],
            payload_json=json.dumps(item),
            is_simulated=False,
            recorded_at=_parse_iso_dt(item.get("recorded_at")),
        )
        db.session.add(reading)
        ingested.append(reading)

        if r_type == "battery_percentage":
            device.battery_percentage = float(item["value"])
        elif r_type == "battery_voltage":
            device.battery_voltage = float(item["value"])

    device.connection_status = "online"
    device.connection_type = "wifi"
    device.is_simulated_mode = False
    device.sensor_status = "Live ESP32 Wi-Fi Telemetry Active"
    device.last_sync_at = utcnow()

    evaluate_device_alerts(device)
    db.session.commit()
    return jsonify({
        "message": f"Ingested {len(ingested)} ESP32 reading(s).",
        "device_uid": device.device_uid,
        "count": len(ingested),
    }), 201


@api_bp.route("/device/bluetooth/status", methods=["POST"])
@api_login_required
def api_device_bluetooth_status():
    """Update exoskeleton Bluetooth LE (Web Bluetooth) connection status for monitoring."""
    data = request.get_json(silent=True) or {}
    patient, err = _resolve_target_patient(data.get("patient_id"))
    if err:
        return err

    device = Device.query.filter_by(patient_id=patient.id).first()
    if not device:
        return jsonify({"error": "No exoskeleton device assigned to this patient."}), 404

    action = (data.get("action") or "").strip().lower()
    if action not in ("connect", "disconnect"):
        return jsonify({"error": "action must be 'connect' or 'disconnect'."}), 400

    now = utcnow()
    is_sim = bool(data.get("is_simulated", False))
    bt_name = (data.get("bluetooth_device_name") or "ESP32-EXO-BLE").strip()[:120]
    bt_id = (data.get("bluetooth_device_id") or "ble-session").strip()[:120]

    if action == "connect":
        device.connection_type = "bluetooth"
        device.connection_status = "simulated" if is_sim else "online"
        device.is_simulated_mode = is_sim
        device.bluetooth_device_name = bt_name
        device.bluetooth_device_id = bt_id
        device.bluetooth_connected_at = now
        device.last_sync_at = now
        device.sensor_status = (
            f"Bluetooth LE Connected (Simulated Demo: {bt_name})"
            if is_sim
            else f"Bluetooth LE Connected ({bt_name})"
        )
        notif_title = f"Exoskeleton Bluetooth Connected ({bt_name})"
        notif_desc = (
            f"Device {device.device_uid} paired via simulated Bluetooth demo ({bt_name}). Monitoring only."
            if is_sim
            else f"Device {device.device_uid} connected via Web Bluetooth LE ({bt_name}). Monitoring only."
        )
    else:
        device.connection_type = "offline"
        device.connection_status = "offline"
        device.sensor_status = "Bluetooth Disconnected"
        notif_title = f"Exoskeleton Bluetooth Disconnected ({device.device_uid})"
        notif_desc = f"Bluetooth LE connection closed for {device.device_uid}."

    db.session.add(
        Notification(
            user_id=current_user.id,
            patient_id=patient.id,
            title=notif_title,
            description=notif_desc,
            category="device",
            severity="info",
        )
    )
    db.session.commit()
    return jsonify({"message": f"Bluetooth {action} recorded.", "device": device.to_dict()}), 200


@api_bp.route("/device/bluetooth/telemetry", methods=["POST"])
@api_login_required
def api_device_bluetooth_telemetry():
    """Ingest monitoring telemetry received over Web Bluetooth LE (or simulated BLE test)."""
    data = request.get_json(silent=True) or {}
    patient, err = _resolve_target_patient(data.get("patient_id"))
    if err:
        return err

    device = Device.query.filter_by(patient_id=patient.id).first()
    if not device:
        return jsonify({"error": "No exoskeleton device assigned to this patient."}), 404

    items = data.get("readings") if isinstance(data.get("readings"), list) else [data]
    if not items:
        return jsonify({"error": "No readings provided."}), 400

    is_sim = bool(data.get("is_simulated", False))
    bt_name = (data.get("bluetooth_device_name") or device.bluetooth_device_name or "ESP32-EXO-BLE").strip()[:120]
    now = utcnow()
    ingested = []

    for item in items:
        valid, msg = validate_esp32_reading(item)
        if not valid:
            return jsonify({"error": msg}), 400
        r_type = item["reading_type"]
        sensor_name, default_unit = DeviceReading.SUPPORTED_READING_TYPES[r_type]
        reading = DeviceReading(
            device_id=device.id,
            patient_id=patient.id,
            reading_type=r_type,
            sensor_name=sensor_name,
            value=float(item["value"]),
            unit=(item.get("unit") or default_unit)[:30],
            payload_json=json.dumps({"transport": "bluetooth_le", "device_name": bt_name, **item}),
            is_simulated=is_sim,
            recorded_at=_parse_iso_dt(item.get("recorded_at")),
        )
        db.session.add(reading)
        ingested.append(reading)

        if r_type == "battery_percentage":
            device.battery_percentage = float(item["value"])
        elif r_type == "battery_voltage":
            device.battery_voltage = float(item["value"])

    device.connection_type = "bluetooth"
    device.connection_status = "simulated" if is_sim else "online"
    device.is_simulated_mode = is_sim
    device.bluetooth_device_name = bt_name
    device.sensor_status = (
        f"Bluetooth LE Telemetry (Simulated Demo: {bt_name})"
        if is_sim
        else f"Bluetooth LE Telemetry Active ({bt_name})"
    )
    device.last_sync_at = now

    evaluate_device_alerts(device)
    db.session.commit()
    return jsonify({
        "message": f"Ingested {len(ingested)} Bluetooth reading(s).",
        "device": device.to_dict(),
        "readings": [r.to_dict() for r in ingested],
    }), 201


# -------------------- ACTIVITY RECORDS --------------------

@api_bp.route("/activity-records", methods=["GET", "POST"])
@api_login_required
def api_activity_records():
    if request.method == "GET":
        patient, err = _resolve_target_patient(request.args.get("patient_id"))
        if err:
            return err
        limit = min(int(request.args.get("limit", 50)), 200)
        records = (
            ActivityRecord.query.filter_by(patient_id=patient.id)
            .order_by(ActivityRecord.recorded_at.desc())
            .limit(limit)
            .all()
        )
        return jsonify({"records": [r.to_dict() for r in records]}), 200

    data = request.get_json(silent=True) or {}
    patient, err = _resolve_target_patient(data.get("patient_id"))
    if err:
        return err

    a_type = data.get("activity_type")
    if a_type not in ActivityRecord.SUPPORTED_ACTIVITIES:
        return jsonify({"error": f"Invalid activity_type. Allowed: {ActivityRecord.SUPPORTED_ACTIVITIES}"}), 400

    source = data.get("source") or "manual"
    rec = ActivityRecord(
        patient_id=patient.id,
        activity_type=a_type,
        duration_minutes=max(0, int(data.get("duration_minutes", 0))),
        steps=max(0, int(data.get("steps", 0))),
        estimated_distance_m=max(0.0, float(data.get("estimated_distance_m", 0.0))),
        estimated_calories=max(0.0, float(data.get("estimated_calories", 0.0))),
        confidence_pct=float(data["confidence_pct"]) if data.get("confidence_pct") is not None else None,
        source=source,
        is_experimental=(a_type in ActivityRecord.EXPERIMENTAL_ACTIVITIES),
        is_simulated=bool(data.get("is_simulated", source != "manual")),
        notes=(data.get("notes") or "").strip() or None,
        recorded_at=_parse_iso_dt(data.get("recorded_at")),
    )
    db.session.add(rec)
    evaluate_activity_alerts(patient, rec)
    db.session.commit()
    return jsonify({"message": "Activity record created.", "record": rec.to_dict()}), 201


# -------------------- MEDICINES & SCHEDULES --------------------

@api_bp.route("/medicines", methods=["GET", "POST"])
@api_login_required
def api_medicines():
    if request.method == "GET":
        patient, err = _resolve_target_patient(request.args.get("patient_id"))
        if err:
            return err
        sync_data = sync_patient_reminders(patient)
        meds = Medicine.query.filter_by(patient_id=patient.id).order_by(Medicine.created_at.desc()).all()
        return jsonify({
            "medicines": [m.to_dict() for m in meds],
            "today_schedules": [s.to_dict() for s in sync_data["schedules"]],
        }), 200

    data = request.get_json(silent=True) or {}
    patient, err = _resolve_target_patient(data.get("patient_id"))
    if err:
        return err

    name = (data.get("name") or "").strip()
    dosage = (data.get("dosage") or "").strip()
    start_str = data.get("start_date") or utcnow().strftime("%Y-%m-%d")
    if not name or not dosage:
        return jsonify({"error": "Medicine name and dosage are required."}), 400

    start_date = datetime.strptime(start_str, "%Y-%m-%d").date()
    end_date = datetime.strptime(data["end_date"], "%Y-%m-%d").date() if data.get("end_date") else None

    med = Medicine(
        patient_id=patient.id,
        created_by_user_id=current_user.id,
        name=name,
        dosage=dosage,
        frequency=(data.get("frequency") or "Once daily").strip(),
        scheduled_time=(data.get("scheduled_time") or "08:00").strip(),
        start_date=start_date,
        end_date=end_date,
        instructions=(data.get("instructions") or "").strip() or None,
        food_instructions=(data.get("food_instructions") or "As directed").strip(),
    )
    db.session.add(med)
    db.session.flush()
    ensure_schedules_for_medicine(med)
    db.session.commit()
    return jsonify({"message": "Medicine added.", "medicine": med.to_dict()}), 201


@api_bp.route("/medicine-schedule/<int:schedule_id>/status", methods=["PUT"])
@api_login_required
def api_medicine_schedule_status(schedule_id: int):
    sched = MedicineSchedule.query.get_or_404(schedule_id)
    if not can_access_patient(current_user, sched.patient_id):
        return jsonify({"error": "Forbidden."}), 403

    data = request.get_json(silent=True) or {}
    status = data.get("status")
    if status not in MedicineSchedule.VALID_STATUSES:
        return jsonify({"error": f"Invalid status. Allowed: {MedicineSchedule.VALID_STATUSES}"}), 400

    sched.status = status
    sched.taken_at = utcnow() if status == "taken" else None
    if "notes" in data:
        sched.notes = str(data["notes"])[:250]
    db.session.commit()
    return jsonify({"message": "Schedule status updated.", "schedule": sched.to_dict()}), 200


# -------------------- INJURY & MEDICAL RECORDS --------------------

@api_bp.route("/injury-records", methods=["GET", "POST"])
@api_login_required
def api_injury_records():
    if request.method == "GET":
        patient, err = _resolve_target_patient(request.args.get("patient_id"))
        if err:
            return err
        records = (
            InjuryRecord.query.filter_by(patient_id=patient.id)
            .order_by(InjuryRecord.injury_date.desc())
            .all()
        )
        return jsonify({"records": [r.to_dict() for r in records]}), 200

    data = request.get_json(silent=True) or {}
    patient, err = _resolve_target_patient(data.get("patient_id"))
    if err:
        return err

    title = (data.get("title") or "").strip()
    date_str = data.get("injury_date")
    description = (data.get("description") or "").strip()
    if not title or not date_str or not description:
        return jsonify({"error": "title, injury_date, and description are required."}), 400

    rec = InjuryRecord(
        patient_id=patient.id,
        created_by_user_id=current_user.id,
        title=title,
        injury_date=datetime.strptime(date_str, "%Y-%m-%d").date(),
        description=description,
        treatment_info=(data.get("treatment_info") or "").strip() or None,
        doctor_instructions=(data.get("doctor_instructions") or "").strip() or None,
        medical_history=(data.get("medical_history") or "").strip() or None,
        recovery_notes=(data.get("recovery_notes") or "").strip() or None,
        follow_up_info=(data.get("follow_up_info") or "").strip() or None,
    )
    db.session.add(rec)
    db.session.commit()
    return jsonify({"message": "Injury record created.", "record": rec.to_dict()}), 201


# -------------------- APPOINTMENTS --------------------

@api_bp.route("/appointments", methods=["GET", "POST"])
@api_login_required
def api_appointments():
    if request.method == "GET":
        patient, err = _resolve_target_patient(request.args.get("patient_id"))
        if err:
            return err
        appts = (
            Appointment.query.filter_by(patient_id=patient.id)
            .order_by(Appointment.appointment_date.asc())
            .all()
        )
        return jsonify({"appointments": [a.to_dict() for a in appts]}), 200

    data = request.get_json(silent=True) or {}
    patient, err = _resolve_target_patient(data.get("patient_id"))
    if err:
        return err

    doctor_name = (data.get("doctor_name") or "").strip()
    date_str = data.get("appointment_date")
    time_str = data.get("appointment_time")
    hospital = (data.get("hospital_or_clinic") or "").strip()
    if not doctor_name or not date_str or not time_str or not hospital:
        return jsonify({"error": "doctor_name, appointment_date, appointment_time, and hospital_or_clinic are required."}), 400

    appt = Appointment(
        patient_id=patient.id,
        created_by_user_id=current_user.id,
        doctor_name=doctor_name,
        appointment_date=datetime.strptime(date_str, "%Y-%m-%d").date(),
        appointment_time=datetime.strptime(time_str, "%H:%M").time(),
        hospital_or_clinic=hospital,
        notes=(data.get("notes") or "").strip() or None,
        status=data.get("status") if data.get("status") in Appointment.VALID_STATUSES else "upcoming",
    )
    db.session.add(appt)
    db.session.commit()
    return jsonify({"message": "Appointment created.", "appointment": appt.to_dict()}), 201


# -------------------- NOTIFICATIONS & REMINDER CHECK --------------------

@api_bp.route("/notifications", methods=["GET", "POST"])
@api_login_required
def api_notifications():
    if request.method == "GET":
        notifs = (
            Notification.query.filter_by(user_id=current_user.id)
            .order_by(Notification.created_at.desc())
            .limit(50)
            .all()
        )
        unread = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
        return jsonify({"notifications": [n.to_dict() for n in notifs], "unread_count": unread}), 200

    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()
    description = (data.get("description") or "").strip()
    category = data.get("category") or "health"
    severity = data.get("severity") or "info"
    if not title or not description:
        return jsonify({"error": "title and description are required."}), 400
    if category not in Notification.VALID_CATEGORIES:
        category = "health"
    if severity not in Notification.VALID_SEVERITIES:
        severity = "info"

    pid = data.get("patient_id")
    if pid is not None and not can_access_patient(current_user, int(pid)):
        return jsonify({"error": "Forbidden."}), 403

    notif = Notification(
        user_id=current_user.id,
        patient_id=int(pid) if pid is not None else (current_user.patient_profile.id if current_user.patient_profile else None),
        title=title,
        description=description,
        category=category,
        severity=severity,
    )
    db.session.add(notif)
    db.session.commit()
    return jsonify({"message": "Notification created.", "notification": notif.to_dict()}), 201


@api_bp.route("/notifications/<int:notif_id>/read", methods=["PUT"])
@api_login_required
def api_mark_notification_read(notif_id: int):
    notif = Notification.query.filter_by(id=notif_id, user_id=current_user.id).first_or_404()
    notif.is_read = True
    db.session.commit()
    return jsonify({"message": "Notification marked read.", "notification": notif.to_dict()}), 200


@api_bp.route("/reminders/check", methods=["GET"])
@api_login_required
def api_check_reminders():
    patient = resolve_active_patient(current_user)
    if not patient:
        return jsonify({"due_reminders": [], "unread_count": 0}), 200
    sync_data = sync_patient_reminders(patient)
    unread = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
    return jsonify({
        "due_reminders": sync_data["due_reminders"],
        "unread_count": unread,
    }), 200


# -------------------- WINS, CALLETON & PRIVOPS APIs --------------------

@api_bp.route("/wins/status", methods=["GET"])
@api_login_required
def api_wins_status():
    pending = TransmissionQueueItem.query.filter(TransmissionQueueItem.status != "acknowledged").all()
    acks = DeliveryAcknowledgement.query.order_by(DeliveryAcknowledgement.server_received_at.desc()).limit(25).all()
    return jsonify({
        "pending_count": len(pending),
        "acknowledged_count": DeliveryAcknowledgement.query.count(),
        "duplicates_blocked": sum(a.duplicate_attempts_blocked for a in DeliveryAcknowledgement.query.all()),
        "pending_items": [p.to_dict() for p in pending],
        "recent_acknowledgements": [a.to_dict() for a in acks],
    }), 200


@api_bp.route("/wins/enqueue", methods=["POST"])
@api_login_required
def api_wins_enqueue():
    data = request.get_json(silent=True) or {}
    patient, err = _resolve_target_patient(data.get("patient_id"))
    if err:
        return err
    dev = Device.query.filter_by(patient_id=patient.id).first()
    item, suppressed = enqueue_record(
        device_uid=(data.get("device_uid") or (dev.device_uid if dev else f"PAT-{patient.id}")),
        device_id=dev.id if dev else None,
        patient_id=patient.id,
        record_type=data.get("record_type") or "health_reading",
        priority=data.get("priority") or "P2",
        payload=data.get("payload") if isinstance(data.get("payload"), dict) else {"note": "queued"},
        record_uid=data.get("record_uid"),
        deadline_seconds=data.get("deadline_seconds"),
        fingerprint=data.get("fingerprint"),
    )
    return jsonify({
        "suppressed_by_flood_control": suppressed,
        "item": item.to_dict() if item else None,
    }), 201


@api_bp.route("/wins/ingest", methods=["POST"])
def api_wins_ingest():
    """Idempotent server receiver for WINS delivery with device authentication."""
    data = request.get_json(silent=True) or {}
    device, err = _authenticate_esp32_device(data)
    if err:
        return err
    record_uid = (data.get("record_uid") or "").strip()
    if not record_uid:
        return jsonify({"error": "record_uid is required."}), 400
    payload = data.get("payload") or {}
    encoded_bytes = len(json.dumps(payload).encode("utf-8"))
    ack = WinsServerReceiver.receive_record(
        record_uid=record_uid,
        device_uid=device.device_uid,
        record_type=data.get("record_type") or "health_reading",
        priority=data.get("priority") or "P2",
        received_bytes=encoded_bytes,
    )
    return jsonify(ack), 200


@api_bp.route("/wins/sync", methods=["POST"])
@api_login_required
def api_wins_sync():
    data = request.get_json(silent=True) or {}
    net = NetworkSimulator(seed=int(data.get("seed", 42)), scenario=data.get("scenario", "short_windows"), total_duration_s=25.0)
    net.set_manual_connection(True)
    engine = WinsEngine(initial_kbps=float(data.get("initial_kbps", 22.0)))
    stats = engine.run_transmission_cycle(net, session_id="api-sync", max_chunks=int(data.get("max_chunks", 30)))
    return jsonify(stats), 200


@api_bp.route("/analytics/compare", methods=["POST"])
@api_login_required
def api_analytics_compare():
    data = request.get_json(silent=True) or {}
    results = run_comparison_benchmark(
        seed=int(data.get("seed", 42)),
        scenario=data.get("scenario", "emergency_preemption"),
    )
    return jsonify(results), 200


@api_bp.route("/calleton/emergency", methods=["POST"])
@api_login_required
def api_calleton_emergency():
    data = request.get_json(silent=True) or {}
    patient, err = _resolve_target_patient(data.get("patient_id"))
    if err:
        return err
    dev = Device.query.filter_by(patient_id=patient.id).first()
    alert = trigger_local_emergency(
        patient=patient,
        alert_type=data.get("alert_type") or "manual_sos",
        message=data.get("message") or "Emergency SOS triggered",
        reason=data.get("reason") or "API emergency trigger",
        device=dev,
        severity="P0",
        is_simulated=bool(data.get("is_simulated", True)),
    )
    return jsonify({"alert": alert.to_dict()}), 201


@api_bp.route("/privops/logs", methods=["GET"])
@api_login_required
def api_privops_logs():
    if current_user.role == "admin":
        logs = AccessLog.query.order_by(AccessLog.created_at.desc()).limit(50).all()
    else:
        logs = AccessLog.query.filter_by(user_id=current_user.id).order_by(AccessLog.created_at.desc()).limit(50).all()
    return jsonify({"access_logs": [l.to_dict() for l in logs]}), 200
