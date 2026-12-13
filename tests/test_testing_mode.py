"""Comprehensive pytest coverage for CALLETON Synthetic Data & Testing Mode."""
from app.extensions import db
from app.models import (
    Patient,
    Device,
    HealthRecord,
    DeviceEvent,
    EmergencyAlert,
    TransmissionQueueItem,
    DeliveryAcknowledgement,
    ActivityRecord,
)


def _login_admin(client):
    return client.post(
        "/api/login",
        json={"email": "admin@example.com", "password": "AdminPass1!"},
    )


def test_testing_page_loads_with_demo_banner(client, sample_users):
    _login_admin(client)
    res = client.get("/testing")
    assert res.status_code == 200
    assert b"DEMO MODE" in res.data
    assert b"Synthetic Data" in res.data


def test_synthetic_patient_crud_and_genuine_protection(client, sample_users):
    _login_admin(client)

    # Create synthetic patient
    res = client.post(
        "/api/testing/patients",
        json={
            "patient_code": "PAT-TEST-901",
            "full_name": "Meera Nair (Test)",
            "age": 64,
            "gender": "Female",
            "height_cm": 162,
            "weight_kg": 60,
            "blood_group": "O+",
            "mobility_level": "Assisted Walking",
            "emergency_contact": "Test Contact 9000011111",
            "assigned_device": "EXO-002",
        },
    )
    assert res.status_code == 201
    pat = res.get_json()["patient"]
    assert pat["patient_code"] == "PAT-TEST-901"
    assert pat["is_synthetic"] is True
    pat_id = pat["id"]

    # Duplicate patient_code rejected
    dup = client.post(
        "/api/testing/patients",
        json={"patient_code": "PAT-TEST-901", "full_name": "Duplicate Patient"},
    )
    assert dup.status_code == 400
    assert "already exists" in dup.get_json()["error"].lower()

    # Update synthetic patient
    upd = client.put(
        f"/api/testing/patients/{pat_id}",
        json={"age": 65, "mobility_level": "Rehabilitation", "assigned_device": "EXO-003"},
    )
    assert upd.status_code == 200
    assert upd.get_json()["patient"]["age"] == 65

    # Genuine patient cannot be updated or deleted via synthetic testing endpoint
    genuine_id = sample_users["p1_id"]
    refuse_upd = client.put(
        f"/api/testing/patients/{genuine_id}",
        json={"age": 99},
    )
    assert refuse_upd.status_code == 400

    refuse_del = client.delete(f"/api/testing/patients/{genuine_id}")
    assert refuse_del.status_code == 400

    # Delete synthetic patient succeeds
    ok_del = client.delete(f"/api/testing/patients/{pat_id}")
    assert ok_del.status_code == 200


def test_synthetic_health_modes_and_wins_enqueue(client, sample_users):
    _login_admin(client)
    pat_res = client.post(
        "/api/testing/patients",
        json={"patient_code": "PAT-HLTH-1", "full_name": "Health Test", "assigned_device": "EXO-001"},
    )
    pid = pat_res.get_json()["patient"]["id"]

    # Manual reading with all parameters including irregular heartbeat symptom
    r_man = client.post(
        "/api/testing/health",
        json={
            "mode": "manual",
            "patient_id": pid,
            "device_uid": "EXO-001",
            "heart_rate": 84,
            "spo2": 97,
            "bp_systolic": 124,
            "bp_diastolic": 80,
            "temperature_c": 36.8,
            "glucose_fasting": 96,
            "glucose_post_meal": 134,
            "irregular_heartbeat": "Palpitations",
        },
    )
    assert r_man.status_code == 201
    assert len(r_man.get_json()["records"]) >= 7

    # Random normal & abnormal & multiple
    r_norm = client.post("/api/testing/health", json={"mode": "random_normal", "patient_id": pid, "device_uid": "EXO-001"})
    assert r_norm.status_code == 201

    r_abn = client.post("/api/testing/health", json={"mode": "random_abnormal", "patient_id": pid, "device_uid": "EXO-001"})
    assert r_abn.status_code == 201

    r_mult = client.post("/api/testing/health", json={"mode": "multiple", "patient_id": pid, "device_uid": "EXO-001", "count": 3})
    assert r_mult.status_code == 201

    with client.application.app_context():
        assert HealthRecord.query.filter_by(patient_id=pid, is_simulated=True).count() >= 15
        assert TransmissionQueueItem.query.filter_by(is_synthetic=True).count() >= 3


def test_synthetic_device_fault_simulation_and_reset(client, sample_users):
    _login_admin(client)
    pat_res = client.post(
        "/api/testing/patients",
        json={"patient_code": "PAT-DEV-1", "full_name": "Device Test", "assigned_device": "EXO-004"},
    )
    pid = pat_res.get_json()["patient"]["id"]

    for mode in ("normal", "abnormal", "low_battery", "overheating", "motor_fault", "sensor_disconnect", "reset"):
        res = client.post(
            "/api/testing/device",
            json={"mode": mode, "device_uid": "EXO-004", "patient_id": pid},
        )
        assert res.status_code in (200, 201)

    with client.application.app_context():
        dev = Device.query.filter_by(device_uid="EXO-004").first()
        assert dev is not None
        assert dev.fault_status == "Normal"
        assert DeviceEvent.query.filter_by(device_id=dev.id, is_simulated=True).count() >= 3


def test_emergency_simulation_and_batch_limit(client, sample_users):
    _login_admin(client)
    pat_res = client.post(
        "/api/testing/patients",
        json={"patient_code": "PAT-EMRG-1", "full_name": "Emergency Test", "assigned_device": "EXO-002"},
    )
    pid = pat_res.get_json()["patient"]["id"]

    for kind, expected_prio in [
        ("P0_EMERGENCY", "P0"),
        ("P1_HEALTH_WARNING", "P1"),
        ("P1_DEVICE_FAULT", "P1"),
        ("P2_HEALTH", "P2"),
        ("P3_MOVEMENT", "P3"),
        ("P4_HISTORICAL", "P4"),
    ]:
        res = client.post(
            "/api/testing/emergency",
            json={"kind": kind, "patient_id": pid, "device_uid": "EXO-002"},
        )
        assert res.status_code == 201
        body = res.get_json()
        assert body["priority"] == expected_prio
        assert body["record_uid"]
        assert body["status"]

    # Bounded batch generation (asking for 999 caps at 500)
    batch_res = client.post(
        "/api/testing/generate-batch",
        json={"patient_id": pid, "device_uid": "EXO-002", "count": 999, "data_type": "mixed", "scenario": "mixed"},
    )
    assert batch_res.status_code == 201
    bjson = batch_res.get_json()
    assert bjson["generated"] == 500
    assert bjson["capped_limit"] == 500


def test_wins_all_ten_controls_and_benchmark(client, sample_users):
    _login_admin(client)
    pat_res = client.post(
        "/api/testing/patients",
        json={"patient_code": "PAT-WINS-1", "full_name": "WINS Test", "assigned_device": "EXO-001"},
    )
    pid = pat_res.get_json()["patient"]["id"]

    actions = [
        "generate_offline",
        "disconnect",
        "p0_during_tx",
        "run_preemption",
        "simulate_lost_ack",
        "simulate_interrupted",
        "reconnect",
        "test_recovery",
        "test_duplicate",
        "adaptive_sync",
    ]
    for act in actions:
        res = client.post(
            "/api/testing/wins-action",
            json={"action": act, "patient_id": pid, "device_uid": "EXO-001", "seed": 77},
        )
        assert res.status_code == 200, f"Action {act} failed: {res.get_data(as_text=True)}"
        assert "wins" in res.get_json()

    state = client.get("/api/testing/wins-state")
    assert state.status_code == 200
    sjson = state.get_json()
    assert sjson["acked_count"] >= 1
    assert sjson["duplicates_blocked"] >= 1

    # Synthetic benchmark comparing FIFO, Fixed Priority, and WINS
    bench = client.post(
        "/api/testing/benchmark",
        json={"seed": 42, "scenario": "emergency_preemption", "use_synthetic_queue": True},
    )
    assert bench.status_code == 200
    bdata = bench.get_json()
    assert "systems" in bdata
    assert set(bdata["systems"].keys()) == {"fifo", "fixed_priority", "wins"}


def test_clear_synthetic_preserves_genuine_records(client, sample_users):
    _login_admin(client)
    genuine_pid = sample_users["p1_id"]

    # Add a genuine (non-simulated) health record for genuine patient
    with client.application.app_context():
        genuine_hr = HealthRecord(
            patient_id=genuine_pid,
            parameter_type="heart_rate",
            value_primary=72.0,
            unit="bpm",
            source="manual",
            is_simulated=False,
        )
        db.session.add(genuine_hr)
        db.session.commit()
        genuine_hr_id = genuine_hr.id

    # Create synthetic patient + synthetic data
    pat_res = client.post(
        "/api/testing/patients",
        json={"patient_code": "PAT-CLR-1", "full_name": "Cleanup Test", "assigned_device": "EXO-003"},
    )
    syn_pid = pat_res.get_json()["patient"]["id"]
    client.post("/api/testing/health", json={"mode": "random_abnormal", "patient_id": syn_pid, "device_uid": "EXO-003"})
    client.post("/api/testing/device", json={"mode": "motor_fault", "patient_id": syn_pid, "device_uid": "EXO-003"})
    client.post("/api/testing/emergency", json={"kind": "P0_EMERGENCY", "patient_id": syn_pid, "device_uid": "EXO-003"})

    for scope in ("health", "device", "alerts", "all"):
        res = client.post("/api/testing/clear", json={"scope": scope})
        assert res.status_code == 200

    with client.application.app_context():
        # Genuine patient & genuine health record are untouched
        assert db.session.get(Patient, genuine_pid) is not None
        assert db.session.get(HealthRecord, genuine_hr_id) is not None
        # Synthetic records & patient are removed
        assert HealthRecord.query.filter_by(is_simulated=True).count() == 0
        assert DeviceEvent.query.filter_by(is_simulated=True).count() == 0
        assert EmergencyAlert.query.filter_by(is_simulated=True).count() == 0
        assert TransmissionQueueItem.query.filter_by(is_synthetic=True).count() == 0
        assert Patient.query.filter_by(is_synthetic=True).count() == 0

