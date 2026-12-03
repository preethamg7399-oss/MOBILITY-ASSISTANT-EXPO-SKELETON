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
    ActivityRecord,
    Device,
    Notification,
    utcnow,
)
from app.services.device_service import generate_simulated_telemetry


def seed_demo_data() -> None:
    """
    Populate initial sample demonstration accounts and clearly-marked simulated data
    if the database is empty. Never overwrites existing user data.
    """
    if User.query.first() is not None:
        return

    now = utcnow()
    today = now.date()

    # 1. Users: Patient, Caregiver, Admin
    patient_user = User(
        full_name="Aarav Sharma",
        email="patient@calleton.demo",
        role="patient",
        date_of_birth=date(1988, 5, 14),
        phone_number="+91-98765-43210",
        emergency_contact="Meera Sharma (+91-98765-00112)",
    )
    patient_user.set_password("Patient@123")

    caregiver_user = User(
        full_name="Dr. Priya Nair (Caregiver)",
        email="caregiver@calleton.demo",
        role="caregiver",
        date_of_birth=date(1982, 9, 21),
        phone_number="+91-98111-22334",
        emergency_contact="Calleton Rehab Desk (+91-11-4000-2200)",
    )
    caregiver_user.set_password("Caregiver@123")

    admin_user = User(
        full_name="Calleton System Admin",
        email="admin@calleton.demo",
        role="admin",
        phone_number="+91-99000-11223",
        emergency_contact="IT & Biomedical Support",
    )
    admin_user.set_password("Admin@123")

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
