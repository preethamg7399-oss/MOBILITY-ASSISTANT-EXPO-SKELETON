import json
import random
import uuid
from datetime import timedelta
from app.extensions import db
from app.models import (
    User,
    Patient,
    HealthRecord,
    ActivityRecord,
    Device,
    DeviceReading,
    DeviceEvent,
    EmergencyAlert,
    TransmissionQueueItem,
    DeliveryAcknowledgement,
    NetworkEvent,
    Notification,
    SimulationRun,
    utcnow,
)
from app.services.alert_service import evaluate_health_record_alerts, evaluate_device_alerts
from app.services.calleton_service import (
    validate_and_process_vital,
    evaluate_device_health_and_faults,
    trigger_local_emergency,
)
from app.services.privops_service import log_access
from app.wins.storage import enqueue_record, package_routine_records
from app.wins.simulator import NetworkSimulator
from app.wins.engine import WinsEngine, WinsServerReceiver
from app.wins.scheduler import WinsScheduler
from app.wins.benchmark import run_comparison_benchmark, build_workload_from_queue_items

TEST_DEVICE_UIDS = ("EXO-001", "EXO-002", "EXO-003", "EXO-004")
MAX_BATCH_RECORDS = 500

# Interactive WINS network simulation state (WINS itself still never sees future schedules)
_WINS_SIM_STATE = {
    "connected": True,
    "seed": 42,
    "scenario": "short_windows",
    "observed_kbps": 24.0,
}


def get_wins_sim_state() -> dict:
    return dict(_WINS_SIM_STATE)


def ensure_test_device(device_uid: str, patient_id: int | None = None) -> Device:
    """Return existing device or create a simulated test device for EXO-001..EXO-004."""
    clean_uid = (device_uid or "EXO-001").strip().upper()
    dev = Device.query.filter_by(device_uid=clean_uid).first()
    if dev:
        if patient_id is not None and dev.patient_id is None:
            dev.patient_id = patient_id
            db.session.commit()
        return dev

    raw_key = f"calleton-test-{clean_uid.lower()}-key"
    dev = Device(
        device_uid=clean_uid,
        device_code=Device.generate_next_device_code(),
        name=f"CALLETON EXOSKELETON {clean_uid} (TEST)",
        patient_id=patient_id,
        api_key_hash=Device.hash_api_key(raw_key),
        api_key_prefix=raw_key[:12],
        firmware_version="ESP32-Test-Sim",
        connection_status="simulated",
        connection_type="simulated",
        battery_percentage=85.0,
        battery_voltage=24.5,
        temperature_c=35.6,
        vibration_level=0.15,
        fault_status="Normal",
        charging_status="Discharging (In Use)",
        motor_status="Standby (Monitoring Only)",
        sensor_status="Synthetic Test Mode",
        is_simulated_mode=True,
        last_sync_at=utcnow(),
    )
    db.session.add(dev)
    db.session.commit()
    return dev


def ensure_all_test_devices() -> list[Device]:
    devices = []
    for uid in TEST_DEVICE_UIDS:
        devices.append(ensure_test_device(uid))
    return devices


# -------------------- 2. SYNTHETIC PATIENT MANAGEMENT --------------------

def create_synthetic_patient(data: dict, actor_user: User | None = None) -> tuple[Patient | None, str | None]:
    raw_code = (data.get("patient_code") or "").strip().upper()
    full_name = (data.get("full_name") or "").strip()
    if not full_name:
        return None, "Patient Name is required."
    patient_code = raw_code or Patient.generate_next_patient_code()

    if Patient.query.filter_by(patient_code=patient_code).first():
        return None, f"Duplicate Patient ID '{patient_code}' already exists."

    email = f"synthetic.{patient_code.lower()}@test.calleton.local"
    if User.query.filter_by(email=email).first():
        email = f"synthetic.{patient_code.lower()}.{uuid.uuid4().hex[:4]}@test.calleton.local"

    user = User(
        full_name=full_name,
        email=email,
        role="patient",
        phone_number=(data.get("phone_number") or "+91-90000-00000").strip(),
        emergency_contact=(data.get("emergency_contact") or "Test Emergency Contact").strip(),
    )
    user.set_password("S@nTh3t!c_Mob94Vx")
    db.session.add(user)
    db.session.flush()

    patient = Patient(
        user_id=user.id,
        patient_code=patient_code,
        age=int(data["age"]) if data.get("age") not in (None, "") else None,
        gender=(data.get("gender") or "").strip() or None,
        blood_group=(data.get("blood_group") or "").strip() or None,
        height_cm=float(data["height_cm"]) if data.get("height_cm") not in (None, "") else None,
        weight_kg=float(data["weight_kg"]) if data.get("weight_kg") not in (None, "") else None,
        mobility_level=(data.get("mobility_level") or "Assisted Lower-Body Mobility").strip(),
        primary_condition="Synthetic Test Profile (DEMO MODE)",
        is_synthetic=True,
    )
    db.session.add(patient)
    db.session.flush()

    # Make synthetic patient visible to actor and seeded clinicians
    clinicians = User.query.filter(User.role.in_(["doctor", "caregiver"])).all()
    for c in clinicians:
        if patient not in c.assigned_patients:
            c.assigned_patients.append(patient)
    if actor_user and actor_user.role in ("doctor", "caregiver") and patient not in actor_user.assigned_patients:
        actor_user.assigned_patients.append(patient)

    assigned_uid = (data.get("assigned_device") or "").strip().upper()
    if assigned_uid:
        dev = ensure_test_device(assigned_uid)
        dev.patient_id = patient.id

    db.session.commit()
    log_access(actor_user, "create_synthetic_patient", f"patient:{patient.id}", "allowed", patient.id, f"code={patient_code}")
    return patient, None


def update_synthetic_patient(patient_id: int, data: dict, actor_user: User | None = None) -> tuple[Patient | None, str | None]:
    patient = db.session.get(Patient, int(patient_id))
    if not patient:
        return None, "Patient not found."
    if not patient.is_synthetic:
        return None, "Only synthetic test patients can be modified from Testing Mode."

    new_code = (data.get("patient_code") or "").strip().upper()
    if new_code and new_code != (patient.patient_code or ""):
        dup = Patient.query.filter_by(patient_code=new_code).first()
        if dup and dup.id != patient.id:
            return None, f"Duplicate Patient ID '{new_code}' already exists."
        patient.patient_code = new_code

    if data.get("full_name") and patient.user:
        patient.user.full_name = data["full_name"].strip()
    if "emergency_contact" in data and data["emergency_contact"] and patient.user:
        patient.user.emergency_contact = data["emergency_contact"].strip()
    if data.get("age") not in (None, ""):
        patient.age = int(data["age"])
    if "gender" in data:
        patient.gender = (data.get("gender") or "").strip() or None
    if data.get("height_cm") not in (None, ""):
        patient.height_cm = float(data["height_cm"])
    if data.get("weight_kg") not in (None, ""):
        patient.weight_kg = float(data["weight_kg"])
    if "blood_group" in data:
        patient.blood_group = (data.get("blood_group") or "").strip() or None
    if "mobility_level" in data:
        patient.mobility_level = (data.get("mobility_level") or "").strip() or None

    assigned_uid = (data.get("assigned_device") or "").strip().upper()
    if assigned_uid:
        dev = ensure_test_device(assigned_uid)
        dev.patient_id = patient.id

    db.session.commit()
    log_access(actor_user, "update_synthetic_patient", f"patient:{patient.id}", "allowed", patient.id)
    return patient, None


def delete_synthetic_patient(patient_id: int, actor_user: User | None = None) -> tuple[bool, str]:
    patient = db.session.get(Patient, int(patient_id))
    if not patient:
        return False, "Patient not found."
    if not patient.is_synthetic:
        return False, "Refused: genuine patient records cannot be deleted from Testing Mode."

    # Detach devices cleanly
    for dev in Device.query.filter_by(patient_id=patient.id).all():
        dev.patient_id = None

    user_obj = patient.user
    pid = patient.id
    db.session.delete(patient)
    if user_obj:
        db.session.delete(user_obj)
    db.session.commit()
    log_access(actor_user, "delete_synthetic_patient", f"patient:{pid}", "allowed", None)
    return True, f"Deleted synthetic patient #{pid}."


# -------------------- 3. SYNTHETIC HEALTH DATA GENERATOR --------------------

def generate_random_health_payload(abnormal: bool = False) -> dict:
    if abnormal:
        return {
            "heart_rate": random.choice([random.randint(135, 165), random.randint(36, 46)]),
            "spo2": round(random.uniform(83.0, 91.0), 1),
            "systolic": random.randint(155, 185),
            "diastolic": random.randint(95, 115),
            "temperature_c": round(random.uniform(38.6, 40.1), 1),
            "glucose_fasting": random.randint(145, 210),
            "glucose_post_meal": random.randint(200, 275),
            "irregular_heartbeat": "Palpitations, Dizziness",
        }
    return {
        "heart_rate": random.randint(66, 92),
        "spo2": round(random.uniform(96.0, 99.5), 1),
        "systolic": random.randint(110, 126),
        "diastolic": random.randint(70, 82),
        "temperature_c": round(random.uniform(36.3, 37.1), 1),
        "glucose_fasting": random.randint(82, 106),
        "glucose_post_meal": random.randint(115, 148),
        "irregular_heartbeat": "",
    }


def save_synthetic_health_reading(patient: Patient, data: dict, device: Device | None = None) -> dict:
    """Save synthetic health vitals through existing CALLETON health & WINS pipelines."""
    created_records = []
    queued_items = []
    alerts = []
    dev_uid = device.device_uid if device else f"PAT-{patient.id}"

    # HR, SpO2, Temperature -> existing CALLETON validation & false-alert prevention + P2/P0 WINS
    for field, ptype in [("heart_rate", "heart_rate"), ("spo2", "spo2"), ("temperature_c", "temperature")]:
        val = data.get(field)
        if val not in (None, ""):
            res = validate_and_process_vital(
                patient=patient,
                parameter_type=ptype,
                value=float(val),
                source="sensor_simulated",
                device=device,
                is_simulated=True,
                notes="Synthetic Data Mode (DEMO MODE)",
            )
            if res.get("record"):
                created_records.append(res["record"])
            if res.get("alert"):
                alerts.append(res["alert"])

    # Blood Pressure
    sys_val = data.get("systolic") if data.get("systolic") not in (None, "") else data.get("bp_systolic")
    dia_val = data.get("diastolic") if data.get("diastolic") not in (None, "") else data.get("bp_diastolic")
    if sys_val not in (None, "") and dia_val not in (None, ""):
        bp_rec = HealthRecord(
            patient_id=patient.id,
            recorded_by_user_id=patient.user_id,
            parameter_type="blood_pressure",
            value_primary=float(sys_val),
            value_secondary=float(dia_val),
            unit="mmHg",
            source="sensor_simulated",
            notes="Synthetic Data Mode (DEMO MODE)",
            is_simulated=True,
        )
        db.session.add(bp_rec)
        evaluate_health_record_alerts(patient, bp_rec)
        db.session.commit()
        created_records.append(bp_rec.to_dict())
        q_item, _ = enqueue_record(
            device_uid=dev_uid,
            device_id=device.id if device else None,
            patient_id=patient.id,
            record_type="health_reading",
            priority="P2",
            payload=bp_rec.to_dict(),
            is_synthetic=True,
        )
        if q_item:
            queued_items.append(q_item.to_dict())

    # Fasting & Post-Meal Glucose
    for g_field, g_type in [("glucose_fasting", "blood_glucose_fasting"), ("glucose_post_meal", "blood_glucose_post_meal")]:
        if data.get(g_field) not in (None, ""):
            g_rec = HealthRecord(
                patient_id=patient.id,
                recorded_by_user_id=patient.user_id,
                parameter_type=g_type,
                value_primary=float(data[g_field]),
                unit="mg/dL",
                source="sensor_simulated",
                notes="Synthetic Data Mode (DEMO MODE)",
                is_simulated=True,
            )
            db.session.add(g_rec)
            evaluate_health_record_alerts(patient, g_rec)
            db.session.commit()
            created_records.append(g_rec.to_dict())
            q_item, _ = enqueue_record(
                device_uid=dev_uid,
                device_id=device.id if device else None,
                patient_id=patient.id,
                record_type="health_reading",
                priority="P2",
                payload=g_rec.to_dict(),
                is_synthetic=True,
            )
            if q_item:
                queued_items.append(q_item.to_dict())

    # Irregular Heartbeat symptom status (non-diagnostic)
    irr = (data.get("irregular_heartbeat") or "").strip()
    if irr and irr.lower() not in ("none", "normal", "no"):
        irr_rec = HealthRecord(
            patient_id=patient.id,
            recorded_by_user_id=patient.user_id,
            parameter_type="irregular_heartbeat",
            unit="symptom_log",
            source="sensor_simulated",
            symptoms=irr,
            notes="Synthetic irregular heartbeat symptom log (non-diagnostic DEMO MODE)",
            is_simulated=True,
        )
        db.session.add(irr_rec)
        evaluate_health_record_alerts(patient, irr_rec)
        db.session.commit()
        created_records.append(irr_rec.to_dict())

    return {"records": created_records, "queued": queued_items, "alerts": alerts}


# -------------------- 4. SYNTHETIC DEVICE DATA & FAULTS --------------------

def save_synthetic_device_data(device: Device, data: dict) -> dict:
    now = utcnow()
    readings_map = {
        "battery_percentage": ("Battery Voltage/Current Sensor", "%"),
        "battery_voltage": ("Battery Voltage/Current Sensor", "V"),
        "left_hip_angle": ("Left Hip Joint Encoder", "degrees"),
        "right_hip_angle": ("Right Hip Joint Encoder", "degrees"),
        "left_knee_angle": ("Left Knee Joint Encoder", "degrees"),
        "right_knee_angle": ("Right Knee Joint Encoder", "degrees"),
        "waist_imu_pitch": ("Waist IMU Sensor", "degrees"),
        "waist_imu_roll": ("Waist IMU Sensor", "degrees"),
    }

    saved = []
    if device.patient_id:
        for field, (sname, unit) in readings_map.items():
            if data.get(field) not in (None, ""):
                val = float(data[field])
                dr = DeviceReading(
                    device_id=device.id,
                    patient_id=device.patient_id,
                    reading_type=field,
                    sensor_name=sname,
                    value=val,
                    unit=unit,
                    payload_json=json.dumps({"synthetic": True}),
                    is_simulated=True,
                    recorded_at=now,
                )
                db.session.add(dr)
                saved.append(dr)

    if data.get("battery_voltage") not in (None, ""):
        device.battery_voltage = float(data["battery_voltage"])
    if data.get("sensor_status"):
        device.sensor_status = data["sensor_status"].strip()[:60]
    if data.get("connection_status"):
        device.connection_status = data["connection_status"].strip()[:30]
        device.connection_type = "offline" if device.connection_status == "offline" else "simulated"
    device.is_simulated_mode = True
    device.last_sync_at = now
    db.session.commit()

    events = evaluate_device_health_and_faults(
        device=device,
        battery_pct=float(data["battery_percentage"]) if data.get("battery_percentage") not in (None, "") else None,
        temperature_c=float(data["temperature_c"]) if data.get("temperature_c") not in (None, "") else None,
        vibration_level=float(data["vibration_level"]) if data.get("vibration_level") not in (None, "") else None,
        motor_status=data.get("motor_status"),
        is_simulated=True,
    )
    evaluate_device_alerts(device)
    db.session.commit()

    if device.patient_id:
        enqueue_record(
            device_uid=device.device_uid,
            device_id=device.id,
            patient_id=device.patient_id,
            record_type="device_telemetry",
            priority="P3",
            payload={"device_uid": device.device_uid, "battery": device.battery_percentage, "temp_c": device.temperature_c},
            is_synthetic=True,
        )

    return {"device": device.to_dict(), "readings_count": len(saved), "events": [e.to_dict() for e in events]}


def generate_random_device_payload(abnormal: bool = False) -> dict:
    if abnormal:
        return {
            "battery_percentage": round(random.uniform(8.0, 17.0), 1),
            "battery_voltage": round(random.uniform(20.5, 21.8), 2),
            "temperature_c": round(random.uniform(49.0, 56.0), 1),
            "vibration_level": round(random.uniform(2.6, 4.2), 2),
            "left_hip_angle": round(random.uniform(35.0, 62.0), 1),
            "right_hip_angle": round(random.uniform(35.0, 62.0), 1),
            "left_knee_angle": round(random.uniform(55.0, 92.0), 1),
            "right_knee_angle": round(random.uniform(55.0, 92.0), 1),
            "waist_imu_pitch": round(random.uniform(12.0, 22.0), 1),
            "waist_imu_roll": round(random.uniform(-14.0, 14.0), 1),
            "motor_status": "Motor Torque Fault (TEST)",
            "sensor_status": "Abnormal Thresholds (TEST)",
            "connection_status": "simulated",
        }
    return {
        "battery_percentage": round(random.uniform(72.0, 94.0), 1),
        "battery_voltage": round(random.uniform(23.8, 25.2), 2),
        "temperature_c": round(random.uniform(34.5, 37.5), 1),
        "vibration_level": round(random.uniform(0.08, 0.32), 2),
        "left_hip_angle": round(random.uniform(10.0, 26.0), 1),
        "right_hip_angle": round(random.uniform(10.0, 26.0), 1),
        "left_knee_angle": round(random.uniform(16.0, 44.0), 1),
        "right_knee_angle": round(random.uniform(16.0, 44.0), 1),
        "waist_imu_pitch": round(random.uniform(-3.0, 4.0), 1),
        "waist_imu_roll": round(random.uniform(-2.5, 2.5), 1),
        "motor_status": "Standby (Monitoring Only)",
        "sensor_status": "All Sensors Nominal (TEST)",
        "connection_status": "simulated",
    }


# -------------------- 5. EMERGENCY & PRIORITY SIMULATION --------------------

def simulate_priority_event(kind: str, patient: Patient, device: Device | None = None) -> dict:
    """Create a P0..P4 TEST record, save to DB, enqueue in WINS, and return tracking info."""
    dev_uid = device.device_uid if device else f"PAT-{patient.id}"
    dev_id = device.id if device else None

    if kind == "P0_EMERGENCY":
        alert = trigger_local_emergency(
            patient=patient,
            alert_type="manual_sos",
            message="[TEST] Critical Patient Emergency (P0)",
            reason="Synthetic emergency simulation (DEMO MODE)",
            device=device,
            severity="P0",
            is_simulated=True,
        )
        q_item = TransmissionQueueItem.query.filter_by(record_uid=alert.alert_uid).first()
        return {"record_uid": alert.alert_uid, "priority": "P0", "status": q_item.status if q_item else "pending", "type": "TEST P0 Emergency"}

    if kind == "P1_HEALTH_WARNING":
        alert = trigger_local_emergency(
            patient=patient,
            alert_type="vitals_warning",
            message="[TEST] Serious Health Warning (P1)",
            reason="Synthetic P1 health warning (DEMO MODE)",
            device=device,
            severity="P1",
            is_simulated=True,
        )
        q_item = TransmissionQueueItem.query.filter_by(record_uid=alert.alert_uid).first()
        return {"record_uid": alert.alert_uid, "priority": "P1", "status": q_item.status if q_item else "pending", "type": "TEST P1 Health Warning"}

    if kind == "P1_DEVICE_FAULT":
        if device:
            db.session.add(
                DeviceEvent(
                    device_id=device.id,
                    patient_id=patient.id,
                    event_type="motor_fault",
                    severity="warning",
                    description="[TEST] Synthetic P1 Device Fault generated in Testing Mode.",
                    is_simulated=True,
                )
            )
            device.fault_status = "[TEST] Device Fault (P1)"
        uid = f"TEST-P1-DEV-{uuid.uuid4().hex[:8].upper()}"
        q_item, _ = enqueue_record(
            device_uid=dev_uid,
            device_id=dev_id,
            patient_id=patient.id,
            record_type="device_event",
            priority="P1",
            payload={"test": True, "fault": "simulated_p1_device_fault"},
            record_uid=uid,
            deadline_seconds=45,
            is_synthetic=True,
        )
        return {"record_uid": q_item.record_uid, "priority": "P1", "status": q_item.status, "type": "TEST P1 Device Fault"}

    if kind == "P2_HEALTH":
        rec = HealthRecord(
            patient_id=patient.id,
            recorded_by_user_id=patient.user_id,
            parameter_type="heart_rate",
            value_primary=float(random.randint(68, 88)),
            unit="BPM",
            source="sensor_simulated",
            notes="[TEST] Synthetic P2 Health Reading",
            is_simulated=True,
        )
        db.session.add(rec)
        db.session.commit()
        uid = f"TEST-P2-HR-{uuid.uuid4().hex[:8].upper()}"
        q_item, _ = enqueue_record(
            device_uid=dev_uid,
            device_id=dev_id,
            patient_id=patient.id,
            record_type="health_reading",
            priority="P2",
            payload={"test": True, "hr": rec.value_primary},
            record_uid=uid,
            deadline_seconds=120,
            is_synthetic=True,
        )
        return {"record_uid": q_item.record_uid, "priority": "P2", "status": q_item.status, "type": "TEST P2 Health Reading"}

    if kind == "P3_MOVEMENT":
        act = ActivityRecord(
            patient_id=patient.id,
            activity_type=random.choice(["walking", "standing", "sitting"]),
            duration_minutes=10,
            steps=random.randint(150, 600),
            estimated_distance_m=240.0,
            estimated_calories=22.0,
            confidence_pct=85.0,
            source="simulated",
            is_simulated=True,
            notes="[TEST] Synthetic P3 Movement Record",
        )
        db.session.add(act)
        db.session.commit()
        uid = f"TEST-P3-MOV-{uuid.uuid4().hex[:8].upper()}"
        q_item, _ = enqueue_record(
            device_uid=dev_uid,
            device_id=dev_id,
            patient_id=patient.id,
            record_type="activity_summary",
            priority="P3",
            payload={"test": True, "activity": act.activity_type, "steps": act.steps},
            record_uid=uid,
            is_synthetic=True,
        )
        return {"record_uid": q_item.record_uid, "priority": "P3", "status": q_item.status, "type": "TEST P3 Movement"}

    # P4_HISTORICAL
    uid = f"TEST-P4-HIST-{uuid.uuid4().hex[:8].upper()}"
    q_item, _ = enqueue_record(
        device_uid=dev_uid,
        device_id=dev_id,
        patient_id=patient.id,
        record_type="historical_batch",
        priority="P4",
        payload={"test": True, "archive": "synthetic_historical_log_" + ("H" * 240)},
        record_uid=uid,
        is_synthetic=True,
    )
    return {"record_uid": q_item.record_uid, "priority": "P4", "status": q_item.status, "type": "TEST P4 Historical"}


# -------------------- 6. AUTOMATIC BATCH GENERATOR --------------------

def generate_synthetic_batch(
    patient: Patient,
    device: Device | None,
    count: int,
    data_type: str = "mixed",
    scenario: str = "normal",
) -> dict:
    """Generate up to MAX_BATCH_RECORDS (500) realistic synthetic records with unique IDs & timestamps."""
    capped = max(1, min(int(count), MAX_BATCH_RECORDS))
    dev_uid = device.device_uid if device else f"PAT-{patient.id}"
    dev_id = device.id if device else None
    now = utcnow()
    created_count = 0
    queued_count = 0

    for idx in range(capped):
        ts = now - timedelta(seconds=(capped - idx) * 2)
        is_abn = (scenario == "abnormal") or (scenario == "mixed" and idx % 5 == 0)

        if data_type in ("health", "mixed") and (data_type == "health" or idx % 2 == 0):
            hr_val = float(random.randint(135, 158) if is_abn else random.randint(68, 92))
            spo2_val = round(random.uniform(86.0, 91.0) if is_abn else random.uniform(96.0, 99.5), 1)
            rec = HealthRecord(
                patient_id=patient.id,
                recorded_by_user_id=patient.user_id,
                parameter_type="heart_rate",
                value_primary=hr_val,
                unit="BPM",
                source="sensor_simulated",
                notes=f"[TEST] Batch ({scenario})",
                is_simulated=True,
                recorded_at=ts,
            )
            db.session.add(rec)
            prio = "P0" if (is_abn and spo2_val < 88.0) else ("P1" if is_abn else "P2")
            q_item, _ = enqueue_record(
                device_uid=dev_uid,
                device_id=dev_id,
                patient_id=patient.id,
                record_type="health_reading",
                priority=prio,
                payload={"hr": hr_val, "spo2": spo2_val, "batch_idx": idx, "is_simulated": True},
                record_uid=f"AUTO-HLTH-{uuid.uuid4().hex[:10].upper()}",
                is_synthetic=True,
            )
            created_count += 1
            if q_item:
                queued_count += 1
        elif data_type == "emergencies":
            alert_uid = f"AUTO-EMG-{uuid.uuid4().hex[:10].upper()}"
            db.session.add(
                EmergencyAlert(
                    alert_uid=alert_uid,
                    patient_id=patient.id,
                    device_id=dev_id,
                    alert_type="critical_vitals",
                    severity="P0",
                    message=f"[TEST] Synthetic Batch Emergency #{idx + 1}",
                    reason="Batch emergency test",
                    local_alarm_triggered=True,
                    remote_delivery_status="pending",
                    is_simulated=True,
                    created_at=ts,
                )
            )
            q_item, _ = enqueue_record(
                device_uid=dev_uid,
                device_id=dev_id,
                patient_id=patient.id,
                record_type="emergency_alert",
                priority="P0",
                payload={"alert_uid": alert_uid, "test": True},
                record_uid=alert_uid,
                is_synthetic=True,
            )
            created_count += 1
            if q_item:
                queued_count += 1
        else:
            if device and patient.id:
                knee = round(random.uniform(55.0, 88.0) if is_abn else random.uniform(18.0, 44.0), 1)
                db.session.add(
                    DeviceReading(
                        device_id=device.id,
                        patient_id=patient.id,
                        reading_type="left_knee_angle",
                        sensor_name="Left Knee Joint Encoder",
                        value=knee,
                        unit="degrees",
                        is_simulated=True,
                        recorded_at=ts,
                    )
                )
            q_item, _ = enqueue_record(
                device_uid=dev_uid,
                device_id=dev_id,
                patient_id=patient.id,
                record_type="activity_summary" if idx % 2 == 0 else "historical_batch",
                priority="P3" if idx % 2 == 0 else "P4",
                payload={"batch_idx": idx, "device_uid": dev_uid, "test": True},
                record_uid=f"AUTO-DEV-{uuid.uuid4().hex[:10].upper()}",
                is_synthetic=True,
            )
            created_count += 1
            if q_item:
                queued_count += 1

    db.session.commit()
    return {"generated": created_count, "queued": queued_count, "capped_limit": MAX_BATCH_RECORDS}


# -------------------- 7. WINS TESTING CONTROL CENTER --------------------

def execute_wins_test_action(action: str, patient: Patient, device: Device | None = None, seed: int = 42, scenario: str = "short_windows") -> dict:
    dev_uid = device.device_uid if device else f"PAT-{patient.id}"
    dev_id = device.id if device else None

    if action == "generate_offline":
        for prio, rtype, payload in [
            ("P2", "health_reading", {"hr": 77, "spo2": 98.0, "test": True}),
            ("P3", "activity_summary", {"activity": "walking", "steps": 280, "test": True}),
            ("P4", "historical_batch", {"archive": "offline_buffer_" + ("D" * 180), "test": True}),
            ("P2", "health_reading", {"hr": 80, "spo2": 97.5, "test": True}),
        ]:
            enqueue_record(device_uid=dev_uid, device_id=dev_id, patient_id=patient.id, record_type=rtype, priority=prio, payload=payload, is_synthetic=True)
        summary = package_routine_records(dev_uid, min_batch=4)
        db.session.add(NetworkEvent(session_id="testing", event_type="offline_buffer", device_uid=dev_uid, details=f"Generated offline records (+summary {summary.record_uid if summary else 'N/A'}).", is_synthetic=True))
        db.session.commit()
        return {"message": "Generated offline synthetic records in SQLite queue."}

    if action == "disconnect":
        _WINS_SIM_STATE["connected"] = False
        db.session.add(NetworkEvent(session_id="testing", event_type="network_disconnected", device_uid=dev_uid, details="Simulated network disconnection; pending records preserved offline.", is_synthetic=True))
        db.session.commit()
        return {"message": "Simulated network disconnection active (Offline Mode)."}

    if action == "reconnect":
        _WINS_SIM_STATE["connected"] = True
        db.session.add(NetworkEvent(session_id="testing", event_type="network_reconnected", device_uid=dev_uid, details="Simulated network reconnection detected.", is_synthetic=True))
        db.session.commit()
        return {"message": "Simulated network reconnected."}

    if action == "p0_during_tx" or action == "run_preemption":
        _WINS_SIM_STATE["connected"] = True
        enqueue_record(
            device_uid=dev_uid,
            device_id=dev_id,
            patient_id=patient.id,
            record_type="historical_batch",
            priority="P4",
            payload={"archive": "large_routine_stream_" + ("X" * 440), "test": True},
            record_uid=f"TEST-PREEMPT-P4-{uuid.uuid4().hex[:6].upper()}",
            is_synthetic=True,
        )
        net = NetworkSimulator(seed=seed, scenario="emergency_preemption", total_duration_s=30.0)
        net.set_manual_connection(True)
        engine = WinsEngine(initial_kbps=12.0)
        injected = {"done": False}

        def inject_p0(chunk_idx: int):
            if chunk_idx == 1 and not injected["done"]:
                injected["done"] = True
                trigger_local_emergency(
                    patient=patient,
                    alert_type="critical_vitals",
                    message="[TEST] P0 Emergency Arrived Mid-Transmission",
                    reason="Injected during routine P4 chunk transfer",
                    device=device,
                    severity="P0",
                    is_simulated=True,
                )

        stats = engine.run_transmission_cycle(net, session_id=f"test-preempt-{uuid.uuid4().hex[:5]}", max_chunks=25, mid_cycle_callback=inject_p0)
        return {"message": f"Preemption executed: {stats['preemptions']} preemption(s), {len(stats['acknowledged'])} ACKed.", "stats": stats}

    if action == "simulate_lost_ack":
        # Pick highest pending item, send chunks, force lost_ack state
        pending = TransmissionQueueItem.query.filter(TransmissionQueueItem.status != "acknowledged").all()
        if not pending:
            enqueue_record(device_uid=dev_uid, device_id=dev_id, patient_id=patient.id, record_type="health_reading", priority="P2", payload={"test_lost_ack": True}, is_synthetic=True)
            pending = TransmissionQueueItem.query.filter(TransmissionQueueItem.status != "acknowledged").all()
        item, _, _ = WinsScheduler.select_next(pending)
        item.status = "transmitted"
        item.attempts += 1
        item.retry_count += 1
        item.chunks_sent = item.chunks_total
        item.last_error = "ack_lost (simulated)"
        db.session.add(NetworkEvent(session_id="testing", event_type="ack_lost", device_uid=item.device_uid, record_uid=item.record_uid, details=f"[TEST] Simulated lost ACK on {item.record_uid}; retained for recovery.", is_synthetic=True))
        db.session.commit()
        return {"message": f"Simulated lost ACK for {item.record_uid}; retained unacknowledged for retry."}

    if action == "simulate_interrupted":
        pending = TransmissionQueueItem.query.filter(TransmissionQueueItem.status != "acknowledged").all()
        if not pending:
            enqueue_record(device_uid=dev_uid, device_id=dev_id, patient_id=patient.id, record_type="historical_batch", priority="P4", payload={"chunk_test": "Y" * 350}, is_synthetic=True)
            pending = TransmissionQueueItem.query.filter(TransmissionQueueItem.status != "acknowledged").all()
        item, _, _ = WinsScheduler.select_next(pending)
        item.chunks_total = max(2, item.chunks_total)
        item.chunks_sent = 1
        item.status = "pending"
        item.retry_count += 1
        item.last_error = "interrupted_mid_window"
        _WINS_SIM_STATE["connected"] = False
        db.session.add(NetworkEvent(session_id="testing", event_type="interrupted_transmission", device_uid=item.device_uid, record_uid=item.record_uid, details=f"[TEST] Interrupted {item.record_uid} at chunk 1/{item.chunks_total}; network dropped.", is_synthetic=True))
        db.session.commit()
        return {"message": f"Simulated interrupted transmission on {item.record_uid} (chunk 1/{item.chunks_total})."}

    if action == "test_recovery" or action == "adaptive_sync":
        if action == "test_recovery":
            _WINS_SIM_STATE["connected"] = True
        if not _WINS_SIM_STATE["connected"]:
            db.session.add(NetworkEvent(session_id="testing", event_type="window_closed", details="Sync skipped: network is currently disconnected.", is_synthetic=True))
            db.session.commit()
            return {"message": "Network is currently disconnected. Reconnect first to test recovery/sync."}
        net = NetworkSimulator(seed=seed, scenario=scenario, total_duration_s=25.0)
        net.set_manual_connection(True)
        engine = WinsEngine(initial_kbps=_WINS_SIM_STATE["observed_kbps"])
        stats = engine.run_transmission_cycle(net, session_id=f"test-sync-{uuid.uuid4().hex[:5]}", max_chunks=40)
        _WINS_SIM_STATE["observed_kbps"] = stats["observed_kbps"]
        return {"message": f"Adaptive sync complete: {len(stats['acknowledged'])} ACKed, {stats['failed_or_lost_acks']} retry/lost-ACK, {stats['duplicates_blocked']} dups blocked.", "stats": stats}

    if action == "test_duplicate":
        ack = DeliveryAcknowledgement.query.order_by(DeliveryAcknowledgement.server_received_at.desc()).first()
        if not ack:
            return {"message": "No acknowledged record yet; sync a record first to test duplicate prevention."}
        res = WinsServerReceiver.receive_record(
            record_uid=ack.record_uid,
            device_uid=ack.device_uid,
            record_type=ack.record_type,
            priority=ack.priority,
            received_bytes=ack.received_bytes,
            is_synthetic=ack.is_synthetic,
        )
        return {"message": f"Duplicate delivery test on {ack.record_uid}: duplicate_blocked={res['duplicate_blocked']}."}

    return {"message": "Unknown WINS test action."}


# -------------------- 8. SYNTHETIC BENCHMARK --------------------

def run_synthetic_benchmark(seed: int = 42, scenario: str = "emergency_preemption", use_synthetic_queue: bool = True) -> dict:
    custom = None
    if use_synthetic_queue:
        items = TransmissionQueueItem.query.filter_by(is_synthetic=True).order_by(TransmissionQueueItem.created_at.asc()).limit(80).all()
        if len(items) >= 3:
            custom = build_workload_from_queue_items(items)
    results = run_comparison_benchmark(seed=seed, scenario=scenario, custom_workload=custom)
    db.session.add(SimulationRun(seed=seed, scenario_name=results["scenario"], results_json=json.dumps(results)))
    db.session.commit()
    return results


# -------------------- 9. SAFE SYNTHETIC DATA CLEANUP --------------------

def clear_synthetic_data(scope: str, actor_user: User | None = None) -> dict:
    """
    Safely delete ONLY synthetic/simulated records.
    Genuine patient records, genuine health logs, and real user accounts are NEVER deleted.
    """
    deleted = {}
    if scope in ("health", "all"):
        deleted["health_records"] = HealthRecord.query.filter_by(is_simulated=True).delete(synchronize_session=False)
        deleted["activity_records"] = ActivityRecord.query.filter_by(is_simulated=True).delete(synchronize_session=False)

    if scope in ("device", "all"):
        deleted["device_readings"] = DeviceReading.query.filter_by(is_simulated=True).delete(synchronize_session=False)
        deleted["device_events"] = DeviceEvent.query.filter_by(is_simulated=True).delete(synchronize_session=False)
        for dev in Device.query.filter_by(is_simulated_mode=True).all():
            dev.fault_status = "Normal"
            dev.motor_status = "Standby (Monitoring Only)"
            dev.temperature_c = 35.8
            dev.vibration_level = 0.18

    if scope in ("alerts", "all"):
        deleted["emergency_alerts"] = EmergencyAlert.query.filter_by(is_simulated=True).delete(synchronize_session=False)
        deleted["notifications"] = Notification.query.filter(
            (Notification.title.like("%[LOCAL ALARM]%")) | (Notification.title.like("%[TEST]%"))
        ).delete(synchronize_session=False)

    if scope == "all":
        deleted["wins_queue"] = TransmissionQueueItem.query.filter_by(is_synthetic=True).delete(synchronize_session=False)
        deleted["wins_acks"] = DeliveryAcknowledgement.query.filter_by(is_synthetic=True).delete(synchronize_session=False)
        deleted["network_events"] = NetworkEvent.query.filter_by(is_synthetic=True).delete(synchronize_session=False)

        syn_patients = Patient.query.filter_by(is_synthetic=True).all()
        deleted["synthetic_patients"] = len(syn_patients)
        for sp in syn_patients:
            for dev in Device.query.filter_by(patient_id=sp.id).all():
                dev.patient_id = None
            u = sp.user
            db.session.delete(sp)
            if u:
                db.session.delete(u)

    db.session.commit()
    log_access(actor_user, f"clear_synthetic_{scope}", "testing_mode", "allowed", None, json.dumps(deleted))
    return deleted

