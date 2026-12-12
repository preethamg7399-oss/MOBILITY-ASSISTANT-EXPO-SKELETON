from app.extensions import db
from app.models import (
    Patient,
    Device,
    DeviceEvent,
    EmergencyAlert,
    TransmissionQueueItem,
    DeliveryAcknowledgement,
    AccessLog,
    NetworkEvent,
)
from app.wins.simulator import NetworkSimulator
from app.wins.storage import enqueue_record, package_routine_records
from app.wins.engine import WinsEngine, WinsServerReceiver
from app.wins.benchmark import run_comparison_benchmark
from app.services.calleton_service import validate_and_process_vital, evaluate_device_health_and_faults


def test_wins_disconnect_reconnect_and_lost_ack_recovery(app, sample_users):
    with app.app_context():
        p1 = db.session.get(Patient, sample_users["p1_id"])
        dev = Device.query.filter_by(device_uid=sample_users["device_uid"]).first()

        # 1. Offline queuing survives disconnects
        item, suppressed = enqueue_record(
            device_uid=dev.device_uid,
            device_id=dev.id,
            patient_id=p1.id,
            record_type="health_reading",
            priority="P2",
            payload={"hr": 80, "data": "A" * 300},
            record_uid="REC-OFFLINE-01",
        )
        assert not suppressed
        assert item.status == "pending"

        # 2. Network disconnected -> refuses transmission, preserves pending state
        net = NetworkSimulator(seed=10, scenario="short_windows", total_duration_s=30.0)
        net.set_manual_connection(False)
        engine = WinsEngine(initial_kbps=16.0)
        stats_off = engine.run_transmission_cycle(net, session_id="t-off", max_chunks=10)
        assert stats_off["stopped_reason"] == "network_offline"
        assert db.session.get(TransmissionQueueItem, item.id).status == "pending"

        # 3. Network reconnects -> completes & acknowledges
        net.set_manual_connection(True)
        stats_on = engine.run_transmission_cycle(net, session_id="t-on", max_chunks=20)
        assert "REC-OFFLINE-01" in stats_on["acknowledged"]
        assert db.session.get(TransmissionQueueItem, item.id).status == "acknowledged"

        # 4 & 5. Lost ACK / Duplicate delivery blocked idempotently
        ack_dup = WinsServerReceiver.receive_record(
            record_uid="REC-OFFLINE-01",
            device_uid=dev.device_uid,
            record_type="health_reading",
            priority="P2",
            received_bytes=320,
        )
        assert ack_dup["ack"] is True
        assert ack_dup["duplicate_blocked"] is True
        assert DeliveryAcknowledgement.query.filter_by(record_uid="REC-OFFLINE-01").count() == 1


def test_wins_emergency_preemption_during_routine_transfer(app, sample_users):
    with app.app_context():
        p1 = db.session.get(Patient, sample_users["p1_id"])
        dev = Device.query.filter_by(device_uid=sample_users["device_uid"]).first()

        # Large routine P4 record requiring multiple chunks
        routine, _ = enqueue_record(
            device_uid=dev.device_uid,
            device_id=dev.id,
            patient_id=p1.id,
            record_type="historical_batch",
            priority="P4",
            payload={"archive": "Z" * 450},
            record_uid="REC-P4-BIG",
        )

        net = NetworkSimulator(seed=5, scenario="emergency_preemption", total_duration_s=30.0)
        net.set_manual_connection(True)
        engine = WinsEngine(initial_kbps=12.0)
        injected = {"done": False}

        def inject_p0(chunk_idx: int):
            if chunk_idx == 1 and not injected["done"]:
                injected["done"] = True
                enqueue_record(
                    device_uid=dev.device_uid,
                    device_id=dev.id,
                    patient_id=p1.id,
                    record_type="emergency_alert",
                    priority="P0",
                    payload={"alert": "critical_spo2", "spo2": 84},
                    record_uid="EMG-P0-LIVE",
                )

        stats = engine.run_transmission_cycle(
            net,
            session_id="t-preempt",
            max_chunks=30,
            mid_cycle_callback=inject_p0,
        )
        assert stats["preemptions"] >= 1
        assert "EMG-P0-LIVE" in stats["acknowledged"]
        assert "REC-P4-BIG" in stats["acknowledged"]
        # P0 emergency was acknowledged before the paused P4 routine record
        assert stats["acknowledged"].index("EMG-P0-LIVE") < stats["acknowledged"].index("REC-P4-BIG")
        assert NetworkEvent.query.filter_by(event_type="preemption").count() >= 1


def test_wins_storage_capacity_protects_p0_and_smart_packaging(app, sample_users):
    with app.app_context():
        p1 = db.session.get(Patient, sample_users["p1_id"])
        dev = Device.query.filter_by(device_uid=sample_users["device_uid"]).first()

        # Enqueue one P0 emergency and 5 routine P4 items under tight max_capacity=5
        p0_item, _ = enqueue_record(
            device_uid=dev.device_uid,
            patient_id=p1.id,
            record_type="emergency_alert",
            priority="P0",
            payload={"sos": True},
            record_uid="EMG-KEEP-01",
            max_capacity=5,
        )
        for i in range(6):
            enqueue_record(
                device_uid=dev.device_uid,
                patient_id=p1.id,
                record_type="historical_batch",
                priority="P4",
                payload={"idx": i},
                record_uid=f"HIST-CAP-{i}",
                max_capacity=5,
            )

        # P0 critical record must never be evicted
        assert TransmissionQueueItem.query.filter_by(record_uid="EMG-KEEP-01").first() is not None
        assert p0_item.priority == "P0"

        # Smart packaging creates compact summary while preserving raw items
        for j in range(4):
            enqueue_record(
                device_uid=dev.device_uid,
                patient_id=p1.id,
                record_type="health_reading",
                priority="P2",
                payload={"hr": 75 + j},
                record_uid=f"RAW-PKG-{j}",
                max_capacity=100,
            )
        summary = package_routine_records(dev.device_uid, min_batch=4)
        assert summary is not None
        assert summary.is_summary is True
        assert len(summary.get_raw_uids()) >= 4


def test_calleton_sensor_validation_false_alert_prevention_and_battery(app, sample_users):
    with app.app_context():
        p1 = db.session.get(Patient, sample_users["p1_id"])
        dev = Device.query.filter_by(device_uid=sample_users["device_uid"]).first()

        # 8. Sensor disconnect
        res_disc = validate_and_process_vital(p1, "spo2", None, device=dev, is_simulated=True)
        assert res_disc["valid"] is False
        assert res_disc["status"] == "sensor_disconnected"
        assert DeviceEvent.query.filter_by(device_id=dev.id, event_type="sensor_disconnect").count() >= 1

        # 9a. Invalid reading rejected
        res_bad = validate_and_process_vital(p1, "heart_rate", 450.0, device=dev, is_simulated=True)
        assert res_bad["valid"] is False
        assert res_bad["status"] == "invalid_reading"

        # 9b. False alert prevention: single moderate threshold breach does NOT fire P1 alert immediately
        res_warn1 = validate_and_process_vital(p1, "heart_rate", 118.0, device=dev, is_simulated=True)
        assert res_warn1["status"] == "normal"
        # Second consecutive breach confirms warning
        res_warn2 = validate_and_process_vital(p1, "heart_rate", 120.0, device=dev, is_simulated=True)
        assert res_warn2["status"] == "warning_confirmed"

        # 9c. Severe P0 critical reading fires immediately without waiting
        res_crit = validate_and_process_vital(p1, "spo2", 84.0, device=dev, is_simulated=True)
        assert res_crit["status"] == "critical_alert"
        assert EmergencyAlert.query.filter_by(patient_id=p1.id, severity="P0").count() >= 1

        # 10. Low battery event
        evts = evaluate_device_health_and_faults(dev, battery_pct=12.0, is_simulated=True)
        assert any(e.event_type == "low_battery" for e in evts)


def test_privops_replay_protection_and_access_audit(client, app, sample_users):
    # 11. Unauthorized patient access logged as denied
    client.post("/api/login", json={"email": "p1@example.com", "password": "StrongPass1!"})
    res_denied = client.get(f"/api/patient/profile?patient_id={sample_users['p2_id']}")
    assert res_denied.status_code == 403

    # 12. Unregistered device & sequence-number replay detection
    res_unreg = client.post(
        "/api/esp32/telemetry",
        headers={"X-Device-ID": "UNKNOWN-99", "X-Device-Key": "bad"},
        json={"reading_type": "left_knee_angle", "value": 30},
    )
    assert res_unreg.status_code == 401

    res_seq1 = client.post(
        "/api/esp32/telemetry",
        headers={"X-Device-ID": sample_users["device_uid"], "X-Device-Key": sample_users["device_key"]},
        json={"reading_type": "left_knee_angle", "value": 30, "sequence_number": 5},
    )
    assert res_seq1.status_code == 201

    res_replay = client.post(
        "/api/esp32/telemetry",
        headers={"X-Device-ID": sample_users["device_uid"], "X-Device-Key": sample_users["device_key"]},
        json={"reading_type": "left_knee_angle", "value": 32, "sequence_number": 5},
    )
    assert res_replay.status_code == 409

    with app.app_context():
        assert AccessLog.query.filter_by(action="unauthorized_patient_access", status="denied").count() >= 1
        assert AccessLog.query.filter_by(action="replay_detected", status="denied").count() >= 1


def test_benchmark_multi_device_and_new_ui_pages(client, sample_users):
    # 13. Reproducible benchmark across FIFO, Fixed Priority, and WINS
    bench = run_comparison_benchmark(seed=42, scenario="multi_device")
    assert set(bench["systems"].keys()) == {"fifo", "fixed_priority", "wins"}
    assert bench["systems"]["wins"]["emergency_success_rate_pct"] >= bench["systems"]["fifo"]["emergency_success_rate_pct"]

    # New CALLETON pages render cleanly
    client.post("/api/login", json={"email": "p1@example.com", "password": "StrongPass1!"})
    for path in ("/wins", "/privops", "/analytics"):
        res = client.get(path)
        assert res.status_code == 200


def test_fastapi_endpoints():
    from fastapi.testclient import TestClient
    from app.fastapi_server import fastapi_app

    fc = TestClient(fastapi_app)
    r_health = fc.get("/api/v1/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"

    r_comp = fc.post("/api/v1/analytics/compare", json={"seed": 42, "scenario": "short_windows"})
    assert r_comp.status_code == 200
    assert "wins" in r_comp.json()["systems"]

