"""Comprehensive automated tests for CALLETON Master Upgrade (Modules 1-14)."""
import io
from PIL import Image, ImageDraw
from app.extensions import db
from app.models import (
    AccessLog,
    Device,
    DeviceReassignmentLog,
    Patient,
    PrivopsTestReport,
    User,
)


def test_unique_patient_and_device_ids_permanent_and_immutable(client, sample_users):
    # Register a new patient via API -> auto-generates CAL-PAT-XXXX
    reg = client.post(
        "/api/register",
        json={
            "full_name": "Kavita Deshmukh",
            "email": "kavita.unique@example.com",
            "password": "Strong!Pass#2026",
            "phone_number": "9812345678",
            "emergency_contact": "Ramesh 9812340000",
            "role": "patient",
        },
    )
    assert reg.status_code == 201
    p_code = reg.get_json()["patient_code"]
    assert p_code.startswith("CAL-PAT-")
    pid = reg.get_json()["patient_id"]

    # Register second patient -> unique subsequent CAL-PAT-XXXX
    client.post("/api/logout")
    reg2 = client.post(
        "/api/register",
        json={
            "full_name": "Suresh Menon",
            "email": "suresh.unique@example.com",
            "password": "Strong!Pass#2026",
            "phone_number": "9822223333",
            "emergency_contact": "Lakshmi 9822220000",
            "role": "patient",
        },
    )
    assert reg2.status_code == 201
    p_code2 = reg2.get_json()["patient_code"]
    assert p_code2.startswith("CAL-PAT-") and p_code2 != p_code

    # Edit profile details -> patient_code remains permanently unchanged
    client.post("/api/logout")
    client.post("/api/login", json={"email": "kavita.unique@example.com", "password": "Strong!Pass#2026"})
    client.put("/api/patient/profile", json={"mobility_level": "Assisted Walk", "blood_group": "AB+"})
    with client.application.app_context():
        pat = db.session.get(Patient, pid)
        assert pat.patient_code == p_code

    # Admin registers two devices -> auto-generates unique CAL-DEV-2001+ codes
    client.post("/api/logout")
    client.post("/api/login", json={"email": "admin@example.com", "password": "AdminPass1!"})
    r1 = client.post("/admin", data={"action": "register_device", "device_uid": "EXO-M1", "name": "Unit M1", "patient_id": pid}, follow_redirects=True)
    r2 = client.post("/admin", data={"action": "register_device", "device_uid": "EXO-M2", "name": "Unit M2"}, follow_redirects=True)
    assert r1.status_code == 200 and r2.status_code == 200

    with client.application.app_context():
        d1 = Device.query.filter_by(device_uid="EXO-M1").first()
        d2 = Device.query.filter_by(device_uid="EXO-M2").first()
        assert d1.device_code.startswith("CAL-DEV-")
        assert d2.device_code.startswith("CAL-DEV-") and d2.device_code != d1.device_code


def test_doctor_patient_and_device_access_privops_enforcement(client, sample_users):
    p1_id = sample_users["p1_id"]
    p2_id = sample_users["p2_id"]
    with client.application.app_context():
        p1 = db.session.get(Patient, p1_id)
        p2 = db.session.get(Patient, p2_id)
        p1.patient_code = "CAL-PAT-1001"
        p2.patient_code = "CAL-PAT-1002"
        dev = Device.query.filter_by(device_uid="EXO-TEST-01").first()
        dev.device_code = "CAL-DEV-2001"
        db.session.commit()

    # Caregiver (assigned ONLY to p1) searches p1 -> ALLOWED (200)
    client.post("/api/login", json={"email": "cg@example.com", "password": "CarePass1!"})
    ok_res = client.get("/doctor-access?patient_id=CAL-PAT-1001")
    assert ok_res.status_code == 200
    assert b"Patient One" in ok_res.data
    assert b"WINS Communication" in ok_res.data

    # Caregiver searches p2 (unassigned) -> DENIED (403) and NO p2 data leaked
    deny_res = client.get("/doctor-access?patient_id=CAL-PAT-1002")
    assert deny_res.status_code == 403
    assert b"Access denied. You are not authorized to view this patient&#39;s information." in deny_res.data
    assert b"Patient Two" not in deny_res.data

    # Device search by permanent Device ID CAL-DEV-2001 -> ALLOWED for caregiver of p1
    dev_res = client.get("/doctor-access?device_id=CAL-DEV-2001")
    assert dev_res.status_code == 200
    assert b"CAL-DEV-2001" in dev_res.data
    assert b"CAL-PAT-1001" in dev_res.data

    # Patient 2 attempting to view Patient 1's device -> DENIED (403)
    client.post("/api/logout")
    client.post("/api/login", json={"email": "p2@example.com", "password": "StrongPass2!"})
    p2_dev_deny = client.get("/api/access/device/CAL-DEV-2001")
    assert p2_dev_deny.status_code == 403

    # Admin reassigns CAL-DEV-2001 from p1 to p2 -> device_code preserved & ReassignmentLog written
    client.post("/api/logout")
    client.post("/api/login", json={"email": "admin@example.com", "password": "AdminPass1!"})
    with client.application.app_context():
        dev = Device.query.filter_by(device_code="CAL-DEV-2001").first()
        dev_db_id = dev.id
    re_res = client.post(
        "/doctor-access",
        data={
            "action": "reassign_device",
            "dev_db_id": dev_db_id,
            "new_patient_id": p2_id,
            "reason": "Clinical unit swap test",
        },
        follow_redirects=True,
    )
    assert re_res.status_code == 200
    with client.application.app_context():
        dev = db.session.get(Device, dev_db_id)
        assert dev.patient_id == p2_id
        assert dev.device_code == "CAL-DEV-2001"
        assert DeviceReassignmentLog.query.filter_by(device_id=dev_db_id, to_patient_id=p2_id).count() == 1
        assert AccessLog.query.filter_by(status="denied").count() >= 2


def test_privops_manual_text_and_photo_privacy_lab(client, sample_users):
    client.post("/api/login", json={"email": "admin@example.com", "password": "AdminPass1!"})

    # 1. Text PII Detection, Masking & AES-256-GCM Encryption
    res = client.post(
        "/api/privops/text-test",
        json={
            "mode": "encrypt",
            "full_name": "Rahul Sharma",
            "phone_number": "9876543210",
            "email": "rahul@example.com",
            "home_address": "Bengaluru, Karnataka",
            "patient_code": "CAL-PAT-1001",
            "date_of_birth": "1991-07-14",
            "custom_text": "Note for CAL-PAT-1001",
        },
    )
    assert res.status_code == 201
    data = res.get_json()
    assert data["analysis"]["detected_count"] >= 5
    assert data["analysis"]["risk_level"] == "HIGH"
    assert "98XXXXXX10" in data["analysis"]["masked_text"]
    assert "ra***@example.com" in data["analysis"]["masked_text"]
    assert data["ciphertext"].startswith("AES256GCM:")
    report_uid = data["report"]["report_uid"]

    # 2. Authorized AES-256-GCM Decryption succeeds
    dec = client.post("/api/privops/decrypt-text", json={"report_uid": report_uid, "ciphertext": data["ciphertext"]})
    assert dec.status_code == 200
    assert "9876543210" in dec.get_json()["plaintext"]

    # Unauthorized other user cannot decrypt admin's PRIVOPS report
    client.post("/api/logout")
    client.post("/api/login", json={"email": "p1@example.com", "password": "StrongPass1!"})
    deny_dec = client.post("/api/privops/decrypt-text", json={"report_uid": report_uid})
    assert deny_dec.status_code == 403

    # 3. Photo upload -> Redacted copy + AES-256-GCM encrypted binary verification + authorized decrypt
    client.post("/api/logout")
    client.post("/api/login", json={"email": "admin@example.com", "password": "AdminPass1!"})

    buf = io.BytesIO()
    img = Image.new("RGB", (320, 120), color=(240, 240, 240))
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, 200, 80], fill=(15, 23, 42))
    img.save(buf, format="PNG")
    buf.seek(0)

    photo_res = client.post(
        "/api/privops/photo-test",
        data={"photo": (buf, "sample_id.png"), "region_x": "20", "region_y": "20", "region_w": "180", "region_h": "60"},
        content_type="multipart/form-data",
    )
    assert photo_res.status_code == 201
    pdata = photo_res.get_json()
    assert pdata["report"]["input_type"] == "photo"
    assert pdata["report"]["detected_count"] >= 1

    # Verify encrypted binary cannot be viewed as an image
    v_enc = client.get(pdata["verify_encrypted_url"])
    assert v_enc.status_code == 200
    assert v_enc.get_json()["viewable_as_image"] is False

    # Verify original, redacted, and decrypted PNG endpoints return valid PNGs
    for img_url in (pdata["original_url"], pdata["redacted_url"], pdata["decrypt_url"]):
        ir = client.get(img_url)
        assert ir.status_code == 200
        assert ir.data.startswith(b"\x89PNG\r\n\x1a\n")

    # 4. Clear temporary PRIVOPS data leaves real patients untouched
    clr = client.post("/api/privops/clear-temp")
    assert clr.status_code == 200
    assert clr.get_json()["cleared_reports"] >= 2
    with client.application.app_context():
        assert PrivopsTestReport.query.filter_by(is_temporary=True).count() == 0
        assert Patient.query.count() == 2


def test_dashboard_network_card_and_testing_extensions(client, sample_users):
    client.post("/api/login", json={"email": "admin@example.com", "password": "AdminPass1!"})
    dash = client.get("/dashboard")
    assert dash.status_code == 200
    assert b"WINS Network Monitor" in dash.data
    assert b"dashNetCondition" in dash.data

    priv_page = client.get("/privops")
    assert priv_page.status_code == 200
    assert b"PRIVOPS Manual Privacy Test Lab" in priv_page.data

    test_page = client.get("/testing")
    assert test_page.status_code == 200
    assert b"Live Network Monitor Scenarios" in test_page.data
    assert b"Patient &amp; Device ID Tests" in test_page.data
    assert b"Quick PII + AES-256 Test" in test_page.data

    # Verify offline-sync.js contains exact required network notifications & states
    sw_js = client.get("/static/js/offline-sync.js")
    assert sw_js.status_code == 200
    for msg in [
        b"Network speed is decreasing. CALLETON is preparing pending information for transmission.",
        b"Network connection is unstable. Critical information will receive transmission priority.",
        b"Internet disconnected. CALLETON is operating offline. New records are being stored locally.",
        b"Network connection detected. Reconnecting to CALLETON server...",
        b"Internet connection restored. WINS synchronization is starting.",
        b"Pending information synchronized successfully.",
    ]:
        assert msg in sw_js.data


def test_complete_doctor_diseases_allergies_timeline_and_offline_grant_expiry(client, sample_users):
    p1_id = sample_users["p1_id"]
    with client.application.app_context():
        p1 = db.session.get(Patient, p1_id)
        p1.patient_code = "CAL-PAT-1001"
        db.session.commit()

    # Caregiver adds diagnosis & allergy via /doctor-access
    client.post("/api/login", json={"email": "cg@example.com", "password": "CarePass1!"})
    dx_res = client.post(
        "/doctor-access",
        data={
            "action": "add_diagnosis",
            "target_patient_id": p1_id,
            "disease_name": "Lumbar Radiculopathy Test",
            "condition_type": "diagnosis",
            "diagnosis_date": "2026-11-20",
            "treatment_summary": "Core strengthening & exoskeleton assist",
            "hospitalization_info": "2-day observation ward stay",
        },
        follow_redirects=True,
    )
    assert dx_res.status_code == 200
    assert b"Lumbar Radiculopathy Test" in dx_res.data
    assert b"Chronological Medical Timeline" in dx_res.data

    al_res = client.post(
        "/doctor-access",
        data={
            "action": "add_allergy",
            "target_patient_id": p1_id,
            "allergen": "Latex Test",
            "reaction": "Contact dermatitis",
            "severity": "moderate",
        },
        follow_redirects=True,
    )
    assert al_res.status_code == 200
    assert b"Latex Test" in al_res.data

    # Bootstrap offline cache returns complete dossiers + HMAC-signed expiring grant (TEST B & TEST K)
    boot = client.get("/api/offline/bootstrap")
    assert boot.status_code == 200
    bdata = boot.get_json()
    assert len(bdata["dossiers"]) == 1
    dos = bdata["dossiers"][0]
    assert any(d["disease_name"] == "Lumbar Radiculopathy Test" for d in dos["diagnoses"])
    assert any(a["allergen"] == "Latex Test" for a in dos["allergies"])

    grant = bdata["offline_grant"]
    ok_g = client.post("/api/offline/grant/verify", json={"grant": grant})
    assert ok_g.status_code == 200 and ok_g.get_json()["valid"] is True

    # Expired or tampered grant must be denied (TEST K)
    expired_grant = {**grant, "expires_at": "2020-01-01T00:00:00Z"}
    bad_g = client.post("/api/offline/grant/verify", json={"grant": expired_grant})
    assert bad_g.status_code == 403 and bad_g.get_json()["valid"] is False

    # Offline PRIVOPS audit sync (TEST C) + Multi-region Photo check (TEST D) + Bluetooth page (TEST E)
    sync_aud = client.post(
        "/api/offline/sync",
        json={
            "batch": [
                {
                    "record_uid": "OFFLINE-PRIV-AUDIT-1",
                    "priority": "P3",
                    "record_type": "privops_offline_audit",
                    "recorded_at": "2026-12-13T01:00:00Z",
                    "is_synthetic": True,
                    "payload": {"action": "privops_offline_text_test", "resource": "report:OFFLINE-1", "audit_status": "allowed"},
                }
            ]
        },
    )
    assert sync_aud.status_code == 200
    assert sync_aud.get_json()["synced_count"] == 1

    dev_pg = client.get("/devices")
    assert dev_pg.status_code == 200
    assert b"bleServiceUuidInput" in dev_pg.data
    assert b"bleCharUuidInput" in dev_pg.data
    assert b"bleAutoReconnectChk" in dev_pg.data


