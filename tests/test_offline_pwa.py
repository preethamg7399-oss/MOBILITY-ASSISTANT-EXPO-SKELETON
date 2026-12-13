"""Automated tests for CALLETON Android PWA Manifest, Service Worker, Offline Console & WINS Batch Sync."""
from datetime import datetime
from app.extensions import db
from app.models import (
    Patient,
    HealthRecord,
    EmergencyAlert,
    TransmissionQueueItem,
    DeliveryAcknowledgement,
    DeviceEvent,
)


def test_pwa_manifest_service_worker_icons_and_offline_page(client, sample_users):
    # Manifest
    m = client.get("/manifest.json")
    assert m.status_code == 200
    assert "application/manifest+json" in m.content_type
    mdata = m.get_json()
    assert mdata["short_name"] == "CALLETON"
    assert mdata["display"] == "standalone"
    sizes = [i["sizes"] for i in mdata["icons"]]
    assert "192x192" in sizes
    assert "512x512" in sizes

    # PNG Icons
    for icon_path in ("/static/images/icon-192.png", "/static/images/icon-512.png"):
        ir = client.get(icon_path)
        assert ir.status_code == 200
        assert ir.data.startswith(b"\x89PNG\r\n\x1a\n")

    # Root-scoped Service Worker
    sw = client.get("/service-worker.js")
    assert sw.status_code == 200
    assert sw.headers.get("Service-Worker-Allowed") == "/"
    assert b"/offline" in sw.data
    assert b"offline-db.js" in sw.data

    # Offline page renders cleanly unauthenticated (for SW pre-cache) AND authenticated
    off_unauth = client.get("/offline")
    assert off_unauth.status_code == 200
    assert b"CALLETON Offline PWA Console" in off_unauth.data

    client.post("/api/login", json={"email": "p1@example.com", "password": "StrongPass1!"})
    off_auth = client.get("/offline")
    assert off_auth.status_code == 200
    assert b"Android Offline Operations" in off_auth.data


def test_offline_ping_and_bootstrap_isolation(client, sample_users):
    # Ping works unauthenticated (contains zero PHI)
    ping = client.get("/api/offline/ping")
    assert ping.status_code == 200
    assert ping.get_json()["online"] is True

    # Bootstrap requires login
    b_unauth = client.get("/api/offline/bootstrap")
    assert b_unauth.status_code == 401

    # Patient 1 sees ONLY Patient 1
    client.post("/api/login", json={"email": "p1@example.com", "password": "StrongPass1!"})
    b_p1 = client.get("/api/offline/bootstrap")
    assert b_p1.status_code == 200
    pids = [p["id"] for p in b_p1.get_json()["patients"]]
    assert pids == [sample_users["p1_id"]]


def test_offline_wins_sync_p0_priority_dedup_timestamp_and_genuine_protection(client, sample_users):
    client.post("/api/login", json={"email": "p1@example.com", "password": "StrongPass1!"})
    p1_id = sample_users["p1_id"]
    p2_id = sample_users["p2_id"]

    # Send deliberately out-of-order batch: P3, P2, P0, plus an unauthorized P2 patient_id
    batch = [
        {
            "record_uid": "MOB-P3-TEST-001",
            "priority": "P3",
            "record_type": "device_telemetry",
            "patient_id": p1_id,
            "device_uid": "EXO-001",
            "recorded_at": "2026-12-12T10:00:00Z",
            "is_synthetic": True,
            "payload": {"battery_percentage": 76.0, "temperature_c": 36.2, "fault_status": "Normal"},
        },
        {
            "record_uid": "MOB-P2-TEST-001",
            "priority": "P2",
            "record_type": "health_reading",
            "patient_id": p1_id,
            "device_uid": "EXO-001",
            "recorded_at": "2026-12-12T10:01:00Z",
            "is_synthetic": True,
            "payload": {"heart_rate": 88, "spo2": 97.5, "temperature_c": 36.8, "systolic": 122, "diastolic": 80},
        },
        {
            "record_uid": "MOB-P0-TEST-001",
            "priority": "P0",
            "record_type": "emergency_alert",
            "patient_id": p1_id,
            "device_uid": "EXO-001",
            "recorded_at": "2026-12-12T10:02:00Z",
            "is_synthetic": True,
            "payload": {"message": "Offline fall alarm triggered on Android"},
        },
        {
            "record_uid": "MOB-UNAUTH-001",
            "priority": "P0",
            "record_type": "emergency_alert",
            "patient_id": p2_id,
            "is_synthetic": True,
            "payload": {"message": "Should be rejected"},
        },
    ]

    res = client.post("/api/offline/sync", json={"batch": batch})
    assert res.status_code == 200
    body = res.get_json()
    assert body["synced_count"] == 3
    acks = body["acks"]
    # Server must have processed P0 FIRST before P2 and P3
    acked_only = [a for a in acks if a["status"] == "acknowledged"]
    assert [a["priority"] for a in acked_only] == ["P0", "P2", "P3"]
    unauth_ack = next(a for a in acks if a["record_uid"] == "MOB-UNAUTH-001")
    assert unauth_ack["status"] == "rejected"

    # Re-sending identical UIDs must be blocked as idempotent duplicates
    dup_res = client.post("/api/offline/sync", json={"batch": [batch[2], batch[1]]})
    assert dup_res.status_code == 200
    dbody = dup_res.get_json()
    assert dbody["synced_count"] == 0
    assert dbody["duplicates_blocked"] == 2
    assert all(a["status"] == "duplicate" for a in dbody["acks"])

    with client.application.app_context():
        # Original timestamp preserved cleanly on HealthRecord & EmergencyAlert
        emg = EmergencyAlert.query.filter_by(alert_uid="MOB-P0-TEST-001").first()
        assert emg is not None
        assert emg.created_at == datetime(2026, 12, 12, 10, 2, 0)
        assert emg.is_simulated is True

        hr = HealthRecord.query.filter_by(patient_id=p1_id, parameter_type="heart_rate").first()
        assert hr is not None
        assert hr.recorded_at == datetime(2026, 12, 12, 10, 1, 0)
        assert hr.is_simulated is True

        # Genuine patient profile remained completely intact (not synthetic)
        pat = db.session.get(Patient, p1_id)
        assert pat.is_synthetic is False
        assert pat.blood_group == "A+"
        assert DeliveryAcknowledgement.query.filter_by(record_uid="MOB-P0-TEST-001").first().duplicate_attempts_blocked == 1

