import json
from datetime import datetime, date, time, timedelta
from app.extensions import db
from app.models import (
    User,
    Patient,
    HealthRecord,
    Medicine,
    MedicineSchedule,
    InjuryRecord,
    Appointment,
    PatientDiagnosis,
    PatientAllergy,
    ActivityRecord,
    Device,
    Notification,
    DeviceEvent,
    EmergencyAlert,
    TransmissionQueueItem,
    DeliveryAcknowledgement,
    AccessLog,
    NetworkEvent,
    SimulationRun,
    utcnow,
)
from app.services.device_service import generate_simulated_telemetry
from app.wins.storage import enqueue_record
from app.wins.benchmark import run_comparison_benchmark


def seed_demo_data() -> None:
    """
    Populate initial sample demonstration accounts and clearly-marked simulated data
    if the database is empty. Never overwrites existing user data.
    """
    if User.query.first() is not None:
        ensure_calleton_seed()
        return

    now = utcnow()
    today = now.date()

    # 1. Users: Patient, Caregiver, Admin
    patient_user = User(
        full_name="Aarav Sharma",
        email="aarav.sharma@calleton-rehab.org",
        role="patient",
        date_of_birth=date(1988, 5, 14),
        phone_number="+91-98765-43210",
        emergency_contact="Meera Sharma (+91-98765-00112)",
    )
    patient_user.set_password("C@ll3t0n!PtA#72Km")

    caregiver_user = User(
        full_name="Dr. Priya Nair (Caregiver)",
        email="priya.nair@calleton-rehab.org",
        role="caregiver",
        date_of_birth=date(1982, 9, 21),
        phone_number="+91-98111-22334",
        emergency_contact="Calleton Rehab Desk (+91-11-4000-2200)",
    )
    caregiver_user.set_password("C@ll3t0n!CgP#58Qw")

    admin_user = User(
        full_name="Calleton System Admin",
        email="sysadmin.ops@calleton-rehab.org",
        role="admin",
        phone_number="+91-99000-11223",
        emergency_contact="IT & Biomedical Support",
    )
    admin_user.set_password("C@ll3t0n!AdS#86Tz")

    db.session.add_all([patient_user, caregiver_user, admin_user])
    db.session.flush()

    # 2. Patient Profile
    patient = Patient(
        user_id=patient_user.id,
        blood_group="O+",
        height_cm=172.0,
        weight_kg=69.5,
        mobility_level="Supervised Lower-Body Exoskeleton Rehab",
        primary_condition="Post-operative lower-limb gait rehabilitation",
        physician_name="Dr. Vikram Rao",
        physician_contact="+91-98200-55443",
    )
    patient.caregivers.append(caregiver_user)
    db.session.add(patient)
    db.session.flush()

    # 3. Sample Health Records (7-day trends, clearly marked is_simulated=True)
    for days_ago in range(6, -1, -1):
        ts = now - timedelta(days=days_ago, hours=2)
        db.session.add_all([
            HealthRecord(
                patient_id=patient.id,
                recorded_by_user_id=patient_user.id,
                parameter_type="heart_rate",
                value_primary=74 + (days_ago % 5) * 2,
                unit="BPM",
                source="sensor_simulated",
                notes="Sample demonstration trend data",
                is_simulated=True,
                recorded_at=ts,
            ),
            HealthRecord(
                patient_id=patient.id,
                recorded_by_user_id=caregiver_user.id,
                parameter_type="blood_pressure",
                value_primary=118 + (days_ago % 4) * 2,
                value_secondary=76 + (days_ago % 3) * 2,
                unit="mmHg",
                source="sensor_simulated",
                notes="Sample cuff-based monitor entry",
                is_simulated=True,
                recorded_at=ts,
            ),
            HealthRecord(
                patient_id=patient.id,
                recorded_by_user_id=patient_user.id,
                parameter_type="spo2",
                value_primary=97.0 + (days_ago % 2),
                unit="%",
                source="sensor_simulated",
                notes="Sample PPG demonstration value",
                is_simulated=True,
                recorded_at=ts,
            ),
            HealthRecord(
                patient_id=patient.id,
                recorded_by_user_id=patient_user.id,
                parameter_type="temperature",
                value_primary=round(36.6 + (days_ago % 3) * 0.1, 1),
                unit="C",
                source="sensor_simulated",
                notes="Sample thermal demonstration value",
                is_simulated=True,
                recorded_at=ts,
            ),
            HealthRecord(
                patient_id=patient.id,
                recorded_by_user_id=patient_user.id,
                parameter_type="blood_glucose_fasting",
                value_primary=96 + (days_ago % 4) * 3,
                unit="mg/dL",
                source="sensor_simulated",
                notes="Sample fasting glucose monitor reading",
                is_simulated=True,
                recorded_at=ts.replace(hour=7, minute=30),
            ),
            HealthRecord(
                patient_id=patient.id,
                recorded_by_user_id=patient_user.id,
                parameter_type="blood_glucose_post_meal",
                value_primary=132 + (days_ago % 5) * 4,
                unit="mg/dL",
                source="sensor_simulated",
                notes="Sample post-meal glucose monitor reading",
                is_simulated=True,
                recorded_at=ts.replace(hour=14, minute=15),
            ),
        ])

    # 4. Medicines & Today's Schedule
    med1 = Medicine(
        patient_id=patient.id,
        created_by_user_id=caregiver_user.id,
        name="Vitamin D3 + Calcium",
        dosage="1 Tablet (1000 IU)",
        frequency="Once daily",
        scheduled_time="08:00",
        start_date=today - timedelta(days=10),
        end_date=today + timedelta(days=50),
        instructions="Supports bone recovery during physiotherapy.",
        food_instructions="After breakfast",
    )
    med2 = Medicine(
        patient_id=patient.id,
        created_by_user_id=caregiver_user.id,
        name="Physio Muscle Relaxant (Sample)",
        dosage="5 mg",
        frequency="Twice daily",
        scheduled_time="13:00, 21:00",
        start_date=today - timedelta(days=5),
        end_date=today + timedelta(days=10),
        instructions="Take only as prescribed by supervising physician.",
        food_instructions="After meal",
    )
    med3 = Medicine(
        patient_id=patient.id,
        created_by_user_id=caregiver_user.id,
        name="Omega-3 Joint Support",
        dosage="1 Capsule",
        frequency="Once daily",
        scheduled_time="18:00",
        start_date=today - timedelta(days=7),
        end_date=today + timedelta(days=30),
        instructions="Routine nutritional supplement.",
        food_instructions="With evening snack",
    )
    db.session.add_all([med1, med2, med3])
    db.session.flush()

    db.session.add_all([
        MedicineSchedule(
            medicine_id=med1.id,
            patient_id=patient.id,
            scheduled_datetime=datetime.combine(today, time(8, 0)),
            status="taken",
            taken_at=datetime.combine(today, time(8, 12)),
            notes="Sample completed dose",
        ),
        MedicineSchedule(
            medicine_id=med2.id,
            patient_id=patient.id,
            scheduled_datetime=datetime.combine(today, time(13, 0)),
            status="due",
            notes="Sample due dose",
        ),
        MedicineSchedule(
            medicine_id=med3.id,
            patient_id=patient.id,
            scheduled_datetime=datetime.combine(today, time(18, 0)),
            status="upcoming",
        ),
        MedicineSchedule(
            medicine_id=med2.id,
            patient_id=patient.id,
            scheduled_datetime=datetime.combine(today, time(21, 0)),
            status="upcoming",
        ),
    ])

    # 5. Activity Records (7 days, clearly marked simulated)
    activity_samples = [
        (0, "walking", 24, 1850, 1380.0, 86.0, 84.0),
        (0, "standing", 18, 120, 80.0, 24.0, 88.0),
        (0, "sitting", 45, 0, 0.0, 32.0, 86.0),
        (1, "walking", 30, 2420, 1810.0, 112.0, 85.0),
        (2, "walking", 22, 1690, 1240.0, 79.0, 82.0),
        (3, "standing", 25, 210, 140.0, 34.0, 89.0),
        (4, "walking", 28, 2150, 1600.0, 98.0, 84.0),
        (5, "resting", 40, 0, 0.0, 28.0, 80.0),
        (6, "walking", 20, 1520, 1120.0, 71.0, 83.0),
    ]
    for d_ago, a_type, dur, steps, dist, cal, conf in activity_samples:
        db.session.add(
            ActivityRecord(
                patient_id=patient.id,
                activity_type=a_type,
                duration_minutes=dur,
                steps=steps,
                estimated_distance_m=dist,
                estimated_calories=cal,
                confidence_pct=conf,
                source="simulated",
                is_experimental=a_type in ActivityRecord.EXPERIMENTAL_ACTIVITIES,
                is_simulated=True,
                notes="Sample demonstration activity session",
                recorded_at=now - timedelta(days=d_ago, hours=1),
            )
        )

    # 6. Injury / Medical Records
    db.session.add_all([
        InjuryRecord(
            patient_id=patient.id,
            created_by_user_id=caregiver_user.id,
            title="Left Knee Ligament Rehabilitation",
            injury_date=today - timedelta(days=45),
            description="Post-surgical mobility support following ACL reconstruction.",
            treatment_info="Guided range-of-motion physiotherapy and assisted gait sessions.",
            doctor_instructions="Limit knee flexion assist under supervision; no unsupervised stair climbing.",
            medical_history="No prior chronic cardiovascular conditions reported.",
            recovery_notes="Steady improvement in symmetrical stride length during controlled sessions.",
            follow_up_info="Orthopedic gait evaluation scheduled next week.",
        ),
        InjuryRecord(
            patient_id=patient.id,
            created_by_user_id=caregiver_user.id,
            title="Initial Exoskeleton Baseline Fitting",
            injury_date=today - timedelta(days=14),
            description="Waist harness and bilateral thigh/shank cuff alignment verified.",
            treatment_info="Passive ankle alignment verified; 4 actuator limits checked on bench.",
            doctor_instructions="Use only under caregiver supervision during Auto Expo Calleton trials.",
            recovery_notes="Comfortable strap pressure; zero skin irritation.",
            follow_up_info="Recheck strap calibration after 10 supervised sessions.",
        ),
    ])

    # 7. Appointments
    db.session.add_all([
        Appointment(
            patient_id=patient.id,
            created_by_user_id=patient_user.id,
            doctor_name="Vikram Rao",
            appointment_date=today + timedelta(days=2),
            appointment_time=time(10, 30),
            hospital_or_clinic="Calleton Rehabilitation & Mobility Center",
            notes="Supervised exoskeleton gait assessment and vitals review.",
            status="upcoming",
        ),
        Appointment(
            patient_id=patient.id,
            created_by_user_id=caregiver_user.id,
            doctor_name="Priya Nair",
            appointment_date=today - timedelta(days=5),
            appointment_time=time(15, 0),
            hospital_or_clinic="Calleton Physiotherapy Wing",
            notes="Completed baseline range-of-motion check.",
            status="completed",
        ),
    ])

    # 8. Wearable Device (EXO-001) + Simulated Telemetry
    _, key_hash, key_prefix = Device.generate_credentials()
    # Use a deterministic demo key hash for EXO-001 in dev/demo while documenting it clearly
    demo_raw_key = "calleton-demo-exo-001-key"
    device = Device(
        device_uid="EXO-001",
        name="AUTO EXPO CALLETON EXOSKELETON",
        patient_id=patient.id,
        api_key_hash=Device.hash_api_key(demo_raw_key),
        api_key_prefix=demo_raw_key[:12],
        firmware_version="ESP32-Proto-v0.1",
        connection_status="simulated",
        battery_percentage=84.0,
        battery_voltage=24.6,
        motor_status="Standby (Monitoring Only)",
        sensor_status="18 Sensors Mapped (Simulated Demo)",
        last_sync_at=now,
        is_simulated_mode=True,
    )
    db.session.add(device)
    db.session.flush()
    generate_simulated_telemetry(device)

    # 9. Initial Notifications
    db.session.add_all([
        Notification(
            user_id=patient_user.id,
            patient_id=patient.id,
            title="Welcome to Mobility Assistant – Auto Expo Calleton",
            description="Sample demonstration data is loaded and clearly labeled. Connect an authorized ESP32 unit to stream live telemetry.",
            category="device",
            severity="info",
        ),
        Notification(
            user_id=patient_user.id,
            patient_id=patient.id,
            title="Medicine Due: Physio Muscle Relaxant (Sample)",
            description="Scheduled 13:00 dose (5 mg, After meal). Mark as taken once completed.",
            category="medicine",
            severity="info",
        ),
        Notification(
            user_id=caregiver_user.id,
            patient_id=patient.id,
            title="Caregiver Access Active for Aarav Sharma",
            description="You are assigned as an authorized caregiver for Aarav Sharma's rehabilitation monitoring.",
            category="health",
            severity="info",
        ),
    ])

    db.session.commit()
    ensure_calleton_seed()


def _rotate_legacy_demo_credentials() -> None:
    """Rotate legacy common demo emails & passwords in existing DBs to non-breached credentials."""
    legacy_map = [
        ("doctor@calleton.demo", "dr.vikram.rao@calleton-rehab.org", "C@ll3t0n!DrV#94Rx"),
        ("patient@calleton.demo", "aarav.sharma@calleton-rehab.org", "C@ll3t0n!PtA#72Km"),
        ("caregiver@calleton.demo", "priya.nair@calleton-rehab.org", "C@ll3t0n!CgP#58Qw"),
        ("admin@calleton.demo", "sysadmin.ops@calleton-rehab.org", "C@ll3t0n!AdS#86Tz"),
        ("patient2@calleton.demo", "rohan.verma@calleton-rehab.org", "C@ll3t0n!PtR#41Bn"),
    ]
    changed = False
    for old_email, new_email, new_pw in legacy_map:
        legacy_user = User.query.filter_by(email=old_email).first()
        if legacy_user and not User.query.filter_by(email=new_email).first():
            legacy_user.email = new_email
            legacy_user.set_password(new_pw)
            changed = True
    if changed:
        db.session.commit()


def ensure_calleton_seed() -> None:
    """Idempotently ensure CALLETON doctor account, multi-device EXO-002, WINS queue & benchmark data exist."""
    now = utcnow()
    _rotate_legacy_demo_credentials()

    doctor_user = User.query.filter_by(email="dr.vikram.rao@calleton-rehab.org").first()
    if not doctor_user:
        doctor_user = User(
            full_name="Dr. Vikram Rao (Doctor)",
            email="dr.vikram.rao@calleton-rehab.org",
            role="doctor",
            date_of_birth=date(1979, 3, 18),
            phone_number="+91-98200-55443",
            emergency_contact="Calleton Clinical Desk",
        )
        doctor_user.set_password("C@ll3t0n!DrV#94Rx")
        db.session.add(doctor_user)
        db.session.flush()

    first_patient = Patient.query.order_by(Patient.id.asc()).first()
    if first_patient and doctor_user not in first_patient.caregivers:
        first_patient.caregivers.append(doctor_user)

    # Second patient & device for multi-device WINS demonstration
    p2_user = User.query.filter_by(email="rohan.verma@calleton-rehab.org").first()
    if not p2_user:
        p2_user = User(
            full_name="Rohan Verma",
            email="rohan.verma@calleton-rehab.org",
            role="patient",
            date_of_birth=date(1974, 11, 2),
            phone_number="+91-98333-77889",
            emergency_contact="Anjali Verma (+91-98333-00119)",
        )
        p2_user.set_password("C@ll3t0n!PtR#41Bn")
        db.session.add(p2_user)
        db.session.flush()

        p2 = Patient(
            user_id=p2_user.id,
            blood_group="B+",
            height_cm=168.0,
            weight_kg=64.0,
            mobility_level="Lower-Limb Gait Assist (Unit 2)",
            primary_condition="Post-stroke mobility recovery (Simulated)",
            physician_name="Dr. Vikram Rao",
        )
        db.session.add(p2)
        db.session.flush()
        p2.caregivers.append(doctor_user)
        cg = User.query.filter_by(role="caregiver").first()
        if cg:
            p2.caregivers.append(cg)

        db.session.add_all([
            HealthRecord(
                patient_id=p2.id,
                recorded_by_user_id=p2_user.id,
                parameter_type="heart_rate",
                value_primary=82.0,
                unit="BPM",
                source="sensor_simulated",
                is_simulated=True,
                recorded_at=now - timedelta(minutes=15),
            ),
            HealthRecord(
                patient_id=p2.id,
                recorded_by_user_id=p2_user.id,
                parameter_type="spo2",
                value_primary=96.5,
                unit="%",
                source="sensor_simulated",
                is_simulated=True,
                recorded_at=now - timedelta(minutes=15),
            ),
            HealthRecord(
                patient_id=p2.id,
                recorded_by_user_id=p2_user.id,
                parameter_type="temperature",
                value_primary=36.8,
                unit="C",
                source="sensor_simulated",
                is_simulated=True,
                recorded_at=now - timedelta(minutes=15),
            ),
        ])
    else:
        p2 = p2_user.patient_profile

    dev2 = Device.query.filter_by(device_uid="EXO-002").first()
    if not dev2 and p2:
        demo_key2 = "calleton-demo-exo-002-key"
        dev2 = Device(
            device_uid="EXO-002",
            name="CALLETON EXOSKELETON UNIT 2",
            patient_id=p2.id,
            api_key_hash=Device.hash_api_key(demo_key2),
            api_key_prefix=demo_key2[:12],
            firmware_version="ESP32-Proto-v0.2",
            connection_status="offline",
            connection_type="offline",
            battery_percentage=28.0,
            battery_voltage=22.9,
            temperature_c=37.4,
            vibration_level=0.24,
            fault_status="Offline (Buffered Locally in WINS)",
            charging_status="Discharging",
            motor_status="Standby (Monitoring Only)",
            sensor_status="Offline Buffer Active",
            last_sync_at=now - timedelta(minutes=22),
            is_simulated_mode=True,
        )
        db.session.add(dev2)
        db.session.flush()
        generate_simulated_telemetry(dev2)
        dev2.connection_status = "offline"
        dev2.connection_type = "offline"

    dev1_fix = Device.query.filter_by(device_uid="EXO-001").first()
    if dev1_fix and dev1_fix.patient_id is None and first_patient:
        dev1_fix.patient_id = first_patient.id

    db.session.commit()

    # Seed WINS queue & delivery records if empty
    if TransmissionQueueItem.query.first() is None and first_patient:
        dev1 = Device.query.filter_by(device_uid="EXO-001").first()
        enqueue_record(
            device_uid="EXO-001",
            device_id=dev1.id if dev1 else None,
            patient_id=first_patient.id,
            record_type="health_reading",
            priority="P2",
            payload={"hr": 76, "spo2": 98, "temp_c": 36.7, "simulated": True},
            record_uid="DEMO-P2-001",
            deadline_seconds=120,
        )
        enqueue_record(
            device_uid="EXO-002",
            device_id=dev2.id if dev2 else None,
            patient_id=p2.id if p2 else first_patient.id,
            record_type="device_event",
            priority="P1",
            payload={"event": "low_battery_warning", "battery_pct": 28.0},
            record_uid="DEMO-P1-001",
            deadline_seconds=45,
        )
        enqueue_record(
            device_uid="EXO-002",
            device_id=dev2.id if dev2 else None,
            patient_id=p2.id if p2 else first_patient.id,
            record_type="activity_summary",
            priority="P3",
            payload={"activity": "walking", "steps": 620, "duration_min": 10},
            record_uid="DEMO-P3-001",
        )
        enqueue_record(
            device_uid="EXO-001",
            device_id=dev1.id if dev1 else None,
            patient_id=first_patient.id,
            record_type="historical_batch",
            priority="P4",
            payload={"batch": "nightly_gait_archive", "samples": 24},
            record_uid="DEMO-P4-001",
        )

        # Sample already-acknowledged item
        ack_item, _ = enqueue_record(
            device_uid="EXO-001",
            device_id=dev1.id if dev1 else None,
            patient_id=first_patient.id,
            record_type="health_reading",
            priority="P2",
            payload={"hr": 74, "spo2": 98, "simulated": True},
            record_uid="DEMO-ACK-001",
        )
        if ack_item:
            ack_item.status = "acknowledged"
            ack_item.chunks_sent = ack_item.chunks_total
            ack_item.acknowledged_at = now - timedelta(minutes=3)
            ack_item.selection_reason = "P2 Balanced urgency+freshness+compactness"
            db.session.add(
                DeliveryAcknowledgement(
                    record_uid="DEMO-ACK-001",
                    device_uid="EXO-001",
                    record_type="health_reading",
                    priority="P2",
                    received_bytes=ack_item.payload_bytes,
                    chunk_count=ack_item.chunks_total,
                    server_received_at=now - timedelta(minutes=3),
                )
            )
        db.session.add(
            NetworkEvent(
                session_id="seed",
                event_type="window_open",
                device_uid="EXO-001",
                record_uid="DEMO-ACK-001",
                details="Initial demonstration sync completed; 4 records queued in offline buffer.",
                throughput_kbps=26.4,
            )
        )
        db.session.commit()

    if DeviceEvent.query.first() is None and dev2:
        db.session.add(
            DeviceEvent(
                device_id=dev2.id,
                patient_id=p2.id if p2 else None,
                event_type="low_battery",
                severity="warning",
                description="Simulated battery warning on EXO-002 (28.0%).",
                is_simulated=True,
            )
        )
        db.session.commit()

    if AccessLog.query.first() is None and first_patient:
        db.session.add(
            AccessLog(
                user_id=doctor_user.id,
                user_email=doctor_user.email,
                user_role=doctor_user.role,
                patient_id=first_patient.id,
                action="view_patient_monitoring",
                resource=f"patient:{first_patient.id}",
                status="allowed",
                ip_address="127.0.0.1",
                details="Initial seeded clinical review audit log",
            )
        )
        db.session.commit()

    if SimulationRun.query.first() is None:
        bench = run_comparison_benchmark(seed=42, scenario="emergency_preemption")
        db.session.add(
            SimulationRun(
                seed=42,
                scenario_name="emergency_preemption",
                results_json=json.dumps(bench),
            )
        )
        db.session.commit()

    # Backfill permanent CAL-PAT-XXXX and CAL-DEV-XXXX IDs on existing rows safely
    code_changed = False
    for pat in Patient.query.order_by(Patient.id.asc()).all():
        if not pat.patient_code:
            pat.patient_code = Patient.generate_next_patient_code()
            code_changed = True
    for dev in Device.query.order_by(Device.id.asc()).all():
        if not dev.device_code:
            dev.device_code = Device.generate_next_device_code()
            code_changed = True
    if code_changed:
        db.session.commit()

    # Seed realistic clearly-labeled diagnoses, allergies & hospitalization history if empty
    if PatientDiagnosis.query.first() is None and first_patient:
        today_d = now.date()
        db.session.add_all([
            PatientDiagnosis(
                patient_id=first_patient.id,
                disease_name="Post-ACL Lower-Limb Mobility Impairment",
                condition_type="diagnosis",
                diagnosis_date=today_d - timedelta(days=48),
                severity="moderate",
                status="active",
                diagnosed_by="Dr. Vikram Rao",
                treatment_summary="Assisted lower-body exoskeleton gait therapy and progressive quadriceps rehabilitation.",
                hospitalization_info="Admitted 3 days at Calleton Orthopedic Wing for ACL arthroscopy & baseline evaluation.",
                notes="Sample demonstration diagnosis record.",
                is_simulated=True,
            ),
            PatientDiagnosis(
                patient_id=first_patient.id,
                disease_name="Seasonal Allergic Rhinitis (Chronic)",
                condition_type="chronic",
                diagnosis_date=today_d - timedelta(days=420),
                severity="mild",
                status="managed",
                diagnosed_by="Dr. Priya Nair",
                treatment_summary="Non-sedating antihistamine PRN during pollen season.",
                hospitalization_info="None (outpatient management).",
                notes="Sample chronic history entry.",
                is_simulated=True,
            ),
        ])
        if p2:
            db.session.add_all([
                PatientDiagnosis(
                    patient_id=p2.id,
                    disease_name="Post-Ischemic Stroke Hemiparesis Recovery",
                    condition_type="diagnosis",
                    diagnosis_date=today_d - timedelta(days=95),
                    severity="moderate",
                    status="managed",
                    diagnosed_by="Dr. Vikram Rao",
                    treatment_summary="Bilateral lower-limb exoskeleton gait symmetry training.",
                    hospitalization_info="10-day neuro-rehab inpatient stabilization prior to outpatient program.",
                    notes="Sample demonstration diagnosis record.",
                    is_simulated=True,
                ),
                PatientDiagnosis(
                    patient_id=p2.id,
                    disease_name="Stage 1 Essential Hypertension",
                    condition_type="chronic",
                    diagnosis_date=today_d - timedelta(days=310),
                    severity="mild",
                    status="managed",
                    diagnosed_by="Dr. Vikram Rao",
                    treatment_summary="Low-sodium diet and BP monitoring during mobility sessions.",
                    is_simulated=True,
                ),
            ])
        db.session.commit()

    if PatientAllergy.query.first() is None and first_patient:
        db.session.add(
            PatientAllergy(
                patient_id=first_patient.id,
                allergen="Penicillin",
                reaction="Mild generalized skin rash",
                severity="moderate",
                notes="Sample demonstration allergy entry.",
                is_simulated=True,
            )
        )
        if p2:
            db.session.add(
                PatientAllergy(
                    patient_id=p2.id,
                    allergen="Sulfa Drugs",
                    reaction="Urticaria / hives",
                    severity="moderate",
                    notes="Sample demonstration allergy entry.",
                    is_simulated=True,
                )
            )
        db.session.commit()
