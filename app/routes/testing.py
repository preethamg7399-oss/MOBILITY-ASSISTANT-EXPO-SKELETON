from flask import Blueprint, render_template, request, jsonify
from flask_login import login_required, current_user
from app.extensions import csrf, db
from app.models import (
    Patient,
    Device,
    HealthRecord,
    DeviceEvent,
    EmergencyAlert,
    TransmissionQueueItem,
    DeliveryAcknowledgement,
    SimulationRun,
)
from app.services.auth_service import get_accessible_patients, resolve_active_patient, can_access_patient
from app.services.testing_service import (
    TEST_DEVICE_UIDS,
    ensure_all_test_devices,
    ensure_test_device,
    get_wins_sim_state,
    create_synthetic_patient,
    update_synthetic_patient,
    delete_synthetic_patient,
    generate_random_health_payload,
    save_synthetic_health_reading,
    generate_random_device_payload,
    save_synthetic_device_data,
    simulate_priority_event,
    generate_synthetic_batch,
    execute_wins_test_action,
    run_synthetic_benchmark,
    clear_synthetic_data,
)
from app.wins.simulator import NetworkSimulator

testing_bp = Blueprint("testing", __name__)


def _wins_testing_snapshot() -> dict:
    all_items = TransmissionQueueItem.query.all()
    pending = [i for i in all_items if i.status != "acknowledged"]
    p_counts = {f"P{r}": sum(1 for i in pending if i.priority_rank == r) for r in range(5)}
    acks = DeliveryAcknowledgement.query.order_by(DeliveryAcknowledgement.server_received_at.desc()).all()
    dups_blocked = sum(a.duplicate_attempts_blocked for a in acks)
    failed_acks = sum(1 for i in pending if i.last_error and "ack" in i.last_error.lower())
    retries = sum(i.retry_count for i in all_items)
    last_sync = acks[0].server_received_at.strftime("%Y-%m-%d %H:%M:%S UTC") if acks else "Never"

    return {
        "pending_count": len(pending),
        "priority_counts": p_counts,
        "acked_count": sum(1 for i in all_items if i.status == "acknowledged"),
        "failed_acks": failed_acks,
        "retry_attempts": retries,
        "duplicates_blocked": dups_blocked,
        "last_sync": last_sync,
        "network": get_wins_sim_state(),
        "recent_queue": [i.to_dict() for i in sorted(pending, key=lambda x: (x.priority_rank, x.id))[:12]],
    }


def _resolve_testing_patient(patient_id=None) -> tuple[Patient | None, tuple | None]:
    if patient_id not in (None, ""):
        try:
            pid = int(patient_id)
        except (TypeError, ValueError):
            return None, (jsonify({"error": "Invalid patient_id."}), 400)
        if not can_access_patient(current_user, pid):
            return None, (jsonify({"error": "Forbidden: unauthorized patient."}), 403)
        p = db.session.get(Patient, pid)
        if not p:
            return None, (jsonify({"error": "Patient not found."}), 404)
        return p, None

    p = resolve_active_patient(current_user) or Patient.query.filter_by(is_synthetic=True).first()
    if not p:
        return None, (jsonify({"error": "Create or select a patient first."}), 400)
    return p, None


@testing_bp.route("/testing", methods=["GET"])
@login_required
def index():
    ensure_all_test_devices()
    patient = resolve_active_patient(current_user)
    accessible_patients = get_accessible_patients(current_user)
    all_patients = Patient.query.order_by(Patient.id.asc()).all() if current_user.role == "admin" else accessible_patients
    synthetic_patients = [p for p in all_patients if p.is_synthetic]
    test_devices = Device.query.filter(Device.device_uid.in_(TEST_DEVICE_UIDS)).order_by(Device.device_uid.asc()).all()
    latest_run = SimulationRun.query.order_by(SimulationRun.created_at.desc()).first()

    return render_template(
        "testing.html",
        patient=patient,
        accessible_patients=accessible_patients,
        all_patients=all_patients,
        synthetic_patients=synthetic_patients,
        test_devices=test_devices,
        wins_snapshot=_wins_testing_snapshot(),
        scenarios=NetworkSimulator.SCENARIOS,
        latest_benchmark=latest_run.get_results() if latest_run else None,
        counts={
            "health_synthetic": HealthRecord.query.filter_by(is_simulated=True).count(),
            "device_events_synthetic": DeviceEvent.query.filter_by(is_simulated=True).count(),
            "emergencies_synthetic": EmergencyAlert.query.filter_by(is_simulated=True).count(),
        },
    )


# -------------------- JSON API ENDPOINTS FOR TESTING MODE --------------------

@testing_bp.route("/api/testing/patients", methods=["GET", "POST"])
@csrf.exempt
@login_required
def api_testing_patients():
    if request.method == "GET":
        patients = Patient.query.order_by(Patient.id.asc()).all() if current_user.role == "admin" else get_accessible_patients(current_user)
        return jsonify({"patients": [p.to_dict() for p in patients]}), 200

    data = request.get_json(silent=True) or {}
    patient, err = create_synthetic_patient(data, actor_user=current_user)
    if err:
        return jsonify({"error": err}), 400
    return jsonify({"message": "Synthetic test patient created.", "patient": patient.to_dict()}), 201


@testing_bp.route("/api/testing/patients/<int:patient_id>", methods=["PUT", "DELETE"])
@csrf.exempt
@login_required
def api_testing_patient_detail(patient_id: int):
    if not can_access_patient(current_user, patient_id):
        return jsonify({"error": "Forbidden."}), 403

    if request.method == "PUT":
        data = request.get_json(silent=True) or {}
        patient, err = update_synthetic_patient(patient_id, data, actor_user=current_user)
        if err:
            return jsonify({"error": err}), 400
        return jsonify({"message": "Synthetic patient updated.", "patient": patient.to_dict()}), 200

    ok, msg = delete_synthetic_patient(patient_id, actor_user=current_user)
    if not ok:
        return jsonify({"error": msg}), 400
    return jsonify({"message": msg}), 200


@testing_bp.route("/api/testing/health", methods=["POST"])
@csrf.exempt
@login_required
def api_testing_health():
    data = request.get_json(silent=True) or {}
    patient, err = _resolve_testing_patient(data.get("patient_id"))
    if err:
        return err
    dev = ensure_test_device(data.get("device_uid")) if data.get("device_uid") else Device.query.filter_by(patient_id=patient.id).first()

    mode = data.get("mode", "manual")
    if mode == "random_normal":
        payload = generate_random_health_payload(abnormal=False)
        res = save_synthetic_health_reading(patient, payload, device=dev)
        return jsonify({"message": "Generated & saved normal synthetic reading.", "generated": payload, **res, "wins": _wins_testing_snapshot()}), 201
    if mode == "random_abnormal":
        payload = generate_random_health_payload(abnormal=True)
        res = save_synthetic_health_reading(patient, payload, device=dev)
        return jsonify({"message": "Generated & saved abnormal synthetic reading.", "generated": payload, **res, "wins": _wins_testing_snapshot()}), 201
    if mode == "multiple":
        count = min(max(1, int(data.get("count", 5))), 50)
        total_saved = 0
        for i in range(count):
            payload = generate_random_health_payload(abnormal=(i % 4 == 0))
            r = save_synthetic_health_reading(patient, payload, device=dev)
            total_saved += len(r["records"])
        return jsonify({"message": f"Generated {count} multi-parameter health sets ({total_saved} records).", "wins": _wins_testing_snapshot()}), 201

    res = save_synthetic_health_reading(patient, data, device=dev)
    return jsonify({"message": "Saved synthetic health reading.", **res, "wins": _wins_testing_snapshot()}), 201


@testing_bp.route("/api/testing/device", methods=["POST"])
@csrf.exempt
@login_required
def api_testing_device():
    data = request.get_json(silent=True) or {}
    dev_uid = (data.get("device_uid") or "EXO-001").strip().upper()
    patient_id = data.get("patient_id")
    pid = int(patient_id) if patient_id not in (None, "") else None
    if pid is not None and not can_access_patient(current_user, pid):
        return jsonify({"error": "Forbidden."}), 403

    dev = ensure_test_device(dev_uid, patient_id=pid)
    if pid is not None and dev.patient_id is None:
        dev.patient_id = pid
        db.session.commit()

    mode = data.get("mode", "manual")
    if mode == "normal":
        payload = generate_random_device_payload(abnormal=False)
    elif mode == "abnormal":
        payload = generate_random_device_payload(abnormal=True)
    elif mode == "low_battery":
        payload = {**generate_random_device_payload(abnormal=False), "battery_percentage": 13.5, "battery_voltage": 21.1, "sensor_status": "Low Battery Warning (TEST)"}
    elif mode == "overheating":
        payload = {**generate_random_device_payload(abnormal=False), "temperature_c": 52.8, "sensor_status": "Over-Temperature Alert (TEST)"}
    elif mode == "motor_fault":
        payload = {**generate_random_device_payload(abnormal=False), "motor_status": "Left Knee Motor Fault (TEST)", "vibration_level": 3.2}
    elif mode == "sensor_disconnect":
        if dev.patient:
            from app.services.calleton_service import validate_and_process_vital
            validate_and_process_vital(dev.patient, "spo2", None, device=dev, is_simulated=True)
        dev.sensor_status = "SpO2 Sensor Disconnected (TEST)"
        db.session.commit()
        return jsonify({"message": f"Simulated sensor disconnection on {dev.device_uid}.", "device": dev.to_dict(), "wins": _wins_testing_snapshot()}), 200
    elif mode == "reset":
        dev.fault_status = "Normal"
        dev.motor_status = "Standby (Monitoring Only)"
        dev.temperature_c = 35.8
        dev.vibration_level = 0.18
        dev.battery_percentage = 85.0
        dev.battery_voltage = 24.6
        dev.charging_status = "Discharging (In Use)"
        dev.sensor_status = "All Sensors Nominal"
        dev.connection_status = "simulated"
        DeviceEvent.query.filter_by(device_id=dev.id, resolved=False).update({"resolved": True})
        db.session.commit()
        return jsonify({"message": f"Reset {dev.device_uid} to normal.", "device": dev.to_dict(), "wins": _wins_testing_snapshot()}), 200
    else:
        payload = data

    res = save_synthetic_device_data(dev, payload)
    return jsonify({"message": f"Saved synthetic device telemetry for {dev.device_uid}.", "generated": payload, **res, "wins": _wins_testing_snapshot()}), 201


@testing_bp.route("/api/testing/emergency", methods=["POST"])
@csrf.exempt
@login_required
def api_testing_emergency():
    data = request.get_json(silent=True) or {}
    patient, err = _resolve_testing_patient(data.get("patient_id"))
    if err:
        return err
    dev = ensure_test_device(data.get("device_uid")) if data.get("device_uid") else Device.query.filter_by(patient_id=patient.id).first()
    kind = data.get("kind", "P0_EMERGENCY")
    result = simulate_priority_event(kind=kind, patient=patient, device=dev)
    return jsonify({**result, "wins": _wins_testing_snapshot()}), 201


@testing_bp.route("/api/testing/generate-batch", methods=["POST"])
@csrf.exempt
@login_required
def api_testing_generate_batch():
    data = request.get_json(silent=True) or {}
    patient, err = _resolve_testing_patient(data.get("patient_id"))
    if err:
        return err
    dev = ensure_test_device(data.get("device_uid"), patient_id=patient.id) if data.get("device_uid") else Device.query.filter_by(patient_id=patient.id).first()
    res = generate_synthetic_batch(
        patient=patient,
        device=dev,
        count=int(data.get("count", 10)),
        data_type=data.get("data_type", "mixed"),
        scenario=data.get("scenario", "normal"),
    )
    return jsonify({"message": f"Generated {res['generated']} synthetic records ({res['queued']} queued in WINS).", **res, "wins": _wins_testing_snapshot()}), 201


@testing_bp.route("/api/testing/wins-action", methods=["POST"])
@csrf.exempt
@login_required
def api_testing_wins_action():
    data = request.get_json(silent=True) or {}
    patient, err = _resolve_testing_patient(data.get("patient_id"))
    if err:
        return err
    dev = ensure_test_device(data.get("device_uid")) if data.get("device_uid") else Device.query.filter_by(patient_id=patient.id).first()
    res = execute_wins_test_action(
        action=data.get("action", "adaptive_sync"),
        patient=patient,
        device=dev,
        seed=int(data.get("seed", 42)),
        scenario=data.get("scenario", "short_windows"),
    )
    return jsonify({**res, "wins": _wins_testing_snapshot()}), 200


@testing_bp.route("/api/testing/wins-state", methods=["GET"])
@login_required
def api_testing_wins_state():
    return jsonify(_wins_testing_snapshot()), 200


@testing_bp.route("/api/testing/benchmark", methods=["POST"])
@csrf.exempt
@login_required
def api_testing_benchmark():
    data = request.get_json(silent=True) or {}
    results = run_synthetic_benchmark(
        seed=int(data.get("seed", 42)),
        scenario=data.get("scenario", "emergency_preemption"),
        use_synthetic_queue=bool(data.get("use_synthetic_queue", True)),
    )
    return jsonify(results), 200


@testing_bp.route("/api/testing/clear", methods=["POST"])
@csrf.exempt
@login_required
def api_testing_clear():
    data = request.get_json(silent=True) or {}
    scope = data.get("scope", "health")
    if scope not in ("health", "device", "alerts", "all"):
        return jsonify({"error": "Invalid scope."}), 400
    deleted = clear_synthetic_data(scope=scope, actor_user=current_user)
    return jsonify({"message": f"Cleared synthetic data ({scope}). Genuine records preserved.", "deleted": deleted, "wins": _wins_testing_snapshot()}), 200

