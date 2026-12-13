import hmac
import hashlib
import json
from datetime import datetime, timedelta, timezone
from flask import (
    Blueprint,
    current_app,
    jsonify,
    make_response,
    render_template,
    request,
    send_from_directory,
)
from flask_login import current_user, login_required
from app.extensions import csrf, db
from app.models import (
    DeliveryAcknowledgement,
    Device,
    DeviceEvent,
    DeviceReading,
    EmergencyAlert,
    HealthRecord,
    NetworkEvent,
    Notification,
    Patient,
    TransmissionQueueItem,
    utcnow,
)
from app.services.alert_service import evaluate_health_record_alerts
from app.services.auth_service import can_access_patient, get_accessible_patients
from app.services.privops_service import log_access
from app.services.testing_service import ensure_all_test_devices, ensure_test_device

pwa_bp = Blueprint("pwa", __name__)

PRIORITY_RANK = {"P0": 0, "P1": 1, "P2": 2, "P3": 3, "P4": 4}


def _parse_iso_utc(raw_ts: str | None) -> datetime:
    if not raw_ts:
        return utcnow()
    try:
        cleaned = str(raw_ts).strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except ValueError:
        return utcnow()


@pwa_bp.route("/manifest.json", methods=["GET"])
def manifest():
    payload = {
        "name": "CALLETON – Assistive Mobility & WINS",
        "short_name": "CALLETON",
        "description": "Offline-first assistive mobility monitoring, emergency response, and WINS priority synchronization.",
        "start_url": "/offline",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait-primary",
        "background_color": "#070f1d",
        "theme_color": "#070f1d",
        "icons": [
            {
                "src": "/static/images/icon-192.png",
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any maskable",
            },
            {
                "src": "/static/images/icon-512.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any maskable",
            },
            {
                "src": "/static/images/logo.svg",
                "sizes": "any",
                "type": "image/svg+xml",
                "purpose": "any",
            },
        ],
        "shortcuts": [
            {
                "name": "Offline Console & Emergency",
                "short_name": "Offline",
                "url": "/offline",
                "icons": [{"src": "/static/images/icon-192.png", "sizes": "192x192"}],
            },
            {
                "name": "Main Dashboard",
                "short_name": "Dashboard",
                "url": "/dashboard",
                "icons": [{"src": "/static/images/icon-192.png", "sizes": "192x192"}],
            },
            {
                "name": "Synthetic Data Testing",
                "short_name": "Testing",
                "url": "/testing",
                "icons": [{"src": "/static/images/icon-192.png", "sizes": "192x192"}],
            },
        ],
    }
    resp = make_response(jsonify(payload), 200)
    resp.headers["Content-Type"] = "application/manifest+json"
    resp.headers["Cache-Control"] = "public, max-age=300"
    return resp


@pwa_bp.route("/service-worker.js", methods=["GET"])
def service_worker():
    static_js_dir = f"{current_app.static_folder}/js"
    resp = make_response(send_from_directory(static_js_dir, "service-worker.js"))
    resp.headers["Content-Type"] = "application/javascript"
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp


@pwa_bp.route("/offline", methods=["GET"])
def offline_console():
    """
    Standalone Android Offline Console & Emergency Page.
    Intentionally renderable as a clean shell without requiring a live session redirect
    so the Service Worker always caches HTTP 200 HTML for genuine zero-network startup.
    Patient data is loaded exclusively from authenticated bootstrap into IndexedDB.
    """
    return render_template("offline.html")


@pwa_bp.route("/api/offline/ping", methods=["GET"])
def api_offline_ping():
    resp = make_response(
        jsonify(
            {
                "online": True,
                "server": "CALLETON",
                "authenticated": bool(current_user.is_authenticated),
                "user_role": current_user.role if current_user.is_authenticated else None,
                "timestamp": utcnow().isoformat() + "Z",
            }
        ),
        200,
    )
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp


def _build_offline_grant(user, patients: list[Patient], ttl_minutes: int = 480) -> dict:
    issued = utcnow()
    ttl = max(1, min(1440, int(ttl_minutes or 480)))
    expires = issued + timedelta(minutes=ttl)
    codes = [p.patient_code or f"CAL-PAT-{1000 + p.id}" for p in patients]
    payload_str = f"{user.id}|{user.role}|{','.join(sorted(codes))}|{expires.isoformat()}Z"
    secret = str(current_app.config.get("SECRET_KEY", "calleton-grant")).encode("utf-8")
    sig = hmac.new(secret, payload_str.encode("utf-8"), hashlib.sha256).hexdigest()
    return {
        "user_id": user.id,
        "user_role": user.role,
        "authorized_patient_codes": codes,
        "issued_at": issued.isoformat() + "Z",
        "expires_at": expires.isoformat() + "Z",
        "ttl_minutes": ttl,
        "signature": sig,
    }


@pwa_bp.route("/api/offline/bootstrap", methods=["GET"])
@login_required
def api_offline_bootstrap():
    """Download authorized patients, full encrypted-ready dossiers, devices, vitals & expiring offline grant."""
    from app.routes.access_portal import build_serializable_patient_dossier

    ensure_all_test_devices()
    patients = get_accessible_patients(current_user)
    if current_user.role == "admin":
        patients = Patient.query.order_by(Patient.id.asc()).all()

    devices = Device.query.order_by(Device.device_uid.asc()).all()
    if current_user.role == "patient" and current_user.patient_profile:
        pid = current_user.patient_profile.id
        devices = [d for d in devices if d.patient_id == pid]

    latest_vitals = []
    recent_emergencies = []
    dossiers = []
    for p in patients:
        dossiers.append(build_serializable_patient_dossier(p))
        recs = (
            HealthRecord.query.filter_by(patient_id=p.id)
            .order_by(HealthRecord.recorded_at.desc())
            .limit(8)
            .all()
        )
        for r in recs:
            latest_vitals.append(r.to_dict())

        emgs = (
            EmergencyAlert.query.filter_by(patient_id=p.id)
            .order_by(EmergencyAlert.created_at.desc())
            .limit(5)
            .all()
        )
        for e in emgs:
            recent_emergencies.append(e.to_dict())

    ttl_min = request.args.get("grant_ttl_minutes", default=480, type=int)
    grant = _build_offline_grant(current_user, patients, ttl_minutes=ttl_min)

    log_access(current_user, "offline_bootstrap_sync", f"patients:{len(patients)}", "allowed", details=f"grant_ttl={ttl_min}m")
    return jsonify(
        {
            "bootstrapped_at": utcnow().isoformat() + "Z",
            "user": {
                "id": current_user.id,
                "full_name": current_user.full_name,
                "role": current_user.role,
            },
            "patients": [p.to_dict() for p in patients],
            "devices": [d.to_dict() for d in devices],
            "latest_vitals": latest_vitals,
            "recent_emergencies": recent_emergencies,
            "dossiers": dossiers,
            "offline_grant": grant,
        }
    ), 200


@pwa_bp.route("/api/offline/grant/verify", methods=["POST"])
@csrf.exempt
@login_required
def api_verify_offline_grant():
    grant = (request.get_json(silent=True) or {}).get("grant") or {}
    codes = sorted(grant.get("authorized_patient_codes") or [])
    payload_str = f"{grant.get('user_id')}|{grant.get('user_role')}|{','.join(codes)}|{grant.get('expires_at')}"
    secret = str(current_app.config.get("SECRET_KEY", "calleton-grant")).encode("utf-8")
    expected = hmac.new(secret, payload_str.encode("utf-8"), hashlib.sha256).hexdigest()
    sig_ok = hmac.compare_digest(str(grant.get("signature") or ""), expected)
    exp_dt = _parse_iso_utc(grant.get("expires_at"))
    not_expired = utcnow() <= exp_dt
    if not sig_ok:
        log_access(current_user, "offline_grant_invalid_sig", "offline_grant", "denied")
        return jsonify({"valid": False, "reason": "Invalid offline grant signature."}), 403
    if not not_expired:
        log_access(current_user, "offline_grant_expired", "offline_grant", "denied")
        return jsonify({"valid": False, "expired": True, "reason": "Offline authorization grant expired."}), 403
    return jsonify({"valid": True, "expires_at": grant.get("expires_at")}), 200


@pwa_bp.route("/api/offline/sync", methods=["POST"])
@csrf.exempt
@login_required
def api_offline_sync():
    """
    Idempotent WINS-ordered batched synchronization endpoint for Android PWA IndexedDB queues.
    Processes P0 emergencies before P1-P4, preserves phone timestamps, prevents duplicates,
    and never overwrites genuine patient records with synthetic test data.
    """
    data = request.get_json(silent=True) or {}
    batch = data.get("batch")
    if not isinstance(batch, list) or len(batch) == 0:
        return jsonify({"error": "Request must contain a non-empty 'batch' list."}), 400
    if len(batch) > 25:
        return jsonify({"error": "Maximum batch size is 25 records per request."}), 400

    # Sort incoming batch on the server as well (P0 first, then P1..P4, oldest timestamp first)
    sorted_batch = sorted(
        batch,
        key=lambda r: (
            PRIORITY_RANK.get(str(r.get("priority", "P2")).upper(), 2),
            str(r.get("recorded_at") or ""),
        ),
    )

    acks = []
    synced_count = 0
    duplicates_blocked = 0
    now = utcnow()

    for entry in sorted_batch:
        record_uid = str(entry.get("record_uid") or "").strip()
        if not record_uid:
            acks.append({"record_uid": None, "status": "rejected", "reason": "Missing record_uid."})
            continue

        prio = str(entry.get("priority") or "P2").upper()
        if prio not in PRIORITY_RANK:
            prio = "P2"
        prio_rank = PRIORITY_RANK[prio]
        record_type = str(entry.get("record_type") or "health_reading").strip()
        payload = entry.get("payload") if isinstance(entry.get("payload"), dict) else {}
        is_syn = bool(entry.get("is_synthetic", True))
        orig_ts = _parse_iso_utc(entry.get("recorded_at"))
        dev_uid = str(entry.get("device_uid") or payload.get("device_uid") or "PHONE-PWA").strip().upper()

        # Idempotent duplicate check (A5 + Data Consistency)
        existing_ack = DeliveryAcknowledgement.query.filter_by(record_uid=record_uid).first()
        if existing_ack:
            existing_ack.duplicate_attempts_blocked += 1
            duplicates_blocked += 1
            db.session.commit()
            acks.append(
                {
                    "record_uid": record_uid,
                    "priority": prio,
                    "status": "duplicate",
                    "reason": "Record already acknowledged; duplicate skipped safely.",
                    "acknowledged_at": existing_ack.server_received_at.isoformat() + "Z",
                }
            )
            continue

        # Resolve and authorize target patient (privops_offline_audit may omit patient_id)
        pid_raw = entry.get("patient_id") or payload.get("patient_id")
        patient = None
        if record_type != "privops_offline_audit":
            if pid_raw not in (None, ""):
                try:
                    pid_int = int(pid_raw)
                except (TypeError, ValueError):
                    acks.append({"record_uid": record_uid, "priority": prio, "status": "rejected", "reason": "Invalid patient_id."})
                    continue
                if not can_access_patient(current_user, pid_int):
                    acks.append({"record_uid": record_uid, "priority": prio, "status": "rejected", "reason": "Unauthorized patient access."})
                    continue
                patient = db.session.get(Patient, pid_int)
            else:
                accessible = get_accessible_patients(current_user)
                patient = accessible[0] if accessible else None

            if not patient:
                acks.append({"record_uid": record_uid, "priority": prio, "status": "rejected", "reason": "Patient not found."})
                continue

        if record_type == "privops_offline_audit":
            log_access(
                current_user,
                action=str(payload.get("action") or "privops_offline_lab")[:80],
                resource=str(payload.get("resource") or f"offline:{record_uid}")[:120],
                status=str(payload.get("audit_status") or "allowed")[:20],
                details=f"Offline PRIVOPS audit synced (recorded_at={orig_ts.isoformat()}Z)",
            )
            encoded_aud = json.dumps(payload, default=str)
            pbytes_aud = max(32, len(encoded_aud.encode("utf-8")))
            q_item_aud = TransmissionQueueItem(
                record_uid=record_uid,
                device_uid=dev_uid,
                patient_id=None,
                record_type=record_type,
                priority=prio,
                priority_rank=prio_rank,
                payload_json=encoded_aud,
                payload_bytes=pbytes_aud,
                status="acknowledged",
                is_synthetic=True,
                created_at=orig_ts,
                last_attempt_at=now,
                acknowledged_at=now,
            )
            db.session.add(q_item_aud)
            db.session.add(
                DeliveryAcknowledgement(
                    record_uid=record_uid,
                    device_uid=dev_uid,
                    record_type=record_type,
                    priority=prio,
                    received_bytes=pbytes_aud,
                    chunk_count=1,
                    is_synthetic=True,
                    server_received_at=now,
                )
            )
            db.session.commit()
            synced_count += 1
            acks.append({"record_uid": record_uid, "priority": prio, "status": "acknowledged", "reason": "Offline PRIVOPS audit synced."})
            continue

        # Guard: if record is synthetic, mark stored medical/sensor rows strictly simulated
        # and NEVER overwrite genuine patient profile attributes.
        effective_simulated = True if is_syn else bool(patient.is_synthetic)

        dev = Device.query.filter_by(device_uid=dev_uid).first()
        if not dev and dev_uid.startswith("EXO-"):
            dev = ensure_test_device(dev_uid)

        # Persist by record_type while preserving original phone timestamp
        if record_type == "emergency_alert":
            msg = str(payload.get("message") or "Offline P0 Emergency triggered on Android PWA.")
            if effective_simulated and "[TEST" not in msg.upper():
                msg = f"[TEST / PHONE OFFLINE] {msg}"
            alert = EmergencyAlert.query.filter_by(alert_uid=record_uid).first()
            if not alert:
                alert = EmergencyAlert(
                    alert_uid=record_uid,
                    patient_id=patient.id,
                    device_id=dev.id if dev else None,
                    alert_type=str(payload.get("alert_type") or "offline_phone_emergency"),
                    severity=prio,
                    message=msg,
                    reason=str(payload.get("reason") or "Triggered offline on Android device; synced via WINS."),
                    local_alarm_triggered=True,
                    remote_delivery_status="acknowledged",
                    acknowledged_at=now,
                    is_simulated=effective_simulated,
                    created_at=orig_ts,
                )
                db.session.add(alert)
                recipients = {patient.user_id} | {cg.id for cg in patient.caregivers}
                for uid in recipients:
                    if uid:
                        db.session.add(
                            Notification(
                                user_id=uid,
                                patient_id=patient.id,
                                title=f"[SYNCED {prio}] Offline Emergency Received",
                                description=f"{msg} (Recorded offline at {orig_ts.isoformat()}Z)",
                                category="health",
                                severity="critical",
                            )
                        )

        elif record_type == "health_reading":
            notes = str(payload.get("notes") or "Entered offline via Android PWA")
            if effective_simulated and "synthetic" not in notes.lower():
                notes = f"[SYNTHETIC / PHONE OFFLINE] {notes}"

            # Support multi-vital offline reading payloads
            vital_specs = []
            if payload.get("heart_rate") not in (None, ""):
                vital_specs.append(("heart_rate", float(payload["heart_rate"]), None, "BPM"))
            if payload.get("spo2") not in (None, ""):
                vital_specs.append(("spo2", float(payload["spo2"]), None, "%"))
            if payload.get("temperature_c") not in (None, ""):
                vital_specs.append(("temperature", float(payload["temperature_c"]), None, "C"))
            if payload.get("systolic") not in (None, "") and payload.get("diastolic") not in (None, ""):
                vital_specs.append(("blood_pressure", float(payload["systolic"]), float(payload["diastolic"]), "mmHg"))
            if payload.get("glucose_fasting") not in (None, ""):
                vital_specs.append(("blood_glucose_fasting", float(payload["glucose_fasting"]), None, "mg/dL"))
            if payload.get("glucose_post_meal") not in (None, ""):
                vital_specs.append(("blood_glucose_post_meal", float(payload["glucose_post_meal"]), None, "mg/dL"))
            if not vital_specs and payload.get("parameter_type"):
                vital_specs.append((
                    str(payload["parameter_type"]),
                    float(payload["value"]) if payload.get("value") not in (None, "") else None,
                    None,
                    str(payload.get("unit") or ""),
                ))

            for ptype, v1, v2, unit in vital_specs:
                rec = HealthRecord(
                    patient_id=patient.id,
                    recorded_by_user_id=current_user.id,
                    parameter_type=ptype,
                    value_primary=v1,
                    value_secondary=v2,
                    unit=unit,
                    source="sensor_simulated" if effective_simulated else "manual",
                    notes=notes,
                    is_simulated=effective_simulated,
                    recorded_at=orig_ts,
                    created_at=now,
                )
                db.session.add(rec)
                db.session.flush()
                evaluate_health_record_alerts(patient, rec)

        elif record_type in ("device_telemetry", "device_event"):
            if dev and effective_simulated:
                if payload.get("battery_percentage") not in (None, ""):
                    dev.battery_percentage = float(payload["battery_percentage"])
                if payload.get("temperature_c") not in (None, ""):
                    dev.temperature_c = float(payload["temperature_c"])
                if payload.get("fault_status"):
                    dev.fault_status = str(payload["fault_status"])[:80]
                dev.last_sync_at = now

                if payload.get("battery_percentage") not in (None, ""):
                    db.session.add(
                        DeviceReading(
                            device_id=dev.id,
                            patient_id=patient.id,
                            reading_type="battery_percentage",
                            value=float(payload["battery_percentage"]),
                            unit="%",
                            is_simulated=effective_simulated,
                            recorded_at=orig_ts,
                        )
                    )
                if payload.get("fault_status") and str(payload["fault_status"]).lower() != "normal":
                    db.session.add(
                        DeviceEvent(
                            device_id=dev.id,
                            patient_id=patient.id,
                            event_type="offline_phone_fault",
                            severity="critical" if prio == "P0" else "warning",
                            description=f"[PHONE OFFLINE] {payload.get('fault_status')}",
                            is_simulated=effective_simulated,
                            created_at=orig_ts,
                        )
                    )

        # Persist synchronized WINS queue + ACK rows (preserve original creation timestamp)
        encoded = json.dumps(payload, default=str)
        pbytes = max(32, len(encoded.encode("utf-8")))
        q_item = TransmissionQueueItem.query.filter_by(record_uid=record_uid).first()
        if not q_item:
            q_item = TransmissionQueueItem(
                record_uid=record_uid,
                device_id=dev.id if dev else None,
                device_uid=dev_uid,
                patient_id=patient.id,
                record_type=record_type,
                priority=prio,
                priority_rank=prio_rank,
                payload_json=encoded,
                payload_bytes=pbytes,
                status="acknowledged",
                attempts=int(entry.get("attempts") or 1),
                retry_count=max(0, int(entry.get("attempts") or 1) - 1),
                chunks_total=1,
                chunks_sent=1,
                selection_reason=f"Synced from Android PWA IndexedDB (Priority {prio})",
                is_synthetic=effective_simulated,
                created_at=orig_ts,
                last_attempt_at=now,
                acknowledged_at=now,
            )
            db.session.add(q_item)
        else:
            q_item.status = "acknowledged"
            q_item.acknowledged_at = now

        ack_row = DeliveryAcknowledgement(
            record_uid=record_uid,
            device_uid=dev_uid,
            record_type=record_type,
            priority=prio,
            received_bytes=pbytes,
            chunk_count=1,
            is_synthetic=effective_simulated,
            server_received_at=now,
        )
        db.session.add(ack_row)
        db.session.commit()

        synced_count += 1
        acks.append(
            {
                "record_uid": record_uid,
                "priority": prio,
                "status": "acknowledged",
                "reason": f"Confirmed ACK by server for {record_type}.",
                "acknowledged_at": now.isoformat() + "Z",
            }
        )

    db.session.add(
        NetworkEvent(
            session_id="android-pwa-sync",
            event_type="android_offline_sync",
            details=f"Android PWA WINS batch sync: {synced_count} ACKed, {duplicates_blocked} duplicate(s) blocked.",
            is_synthetic=any(bool(e.get("is_synthetic", True)) for e in sorted_batch),
        )
    )
    db.session.commit()
    log_access(current_user, "android_offline_wins_sync", f"synced:{synced_count}", "allowed")

    return jsonify(
        {
            "acks": acks,
            "synced_count": synced_count,
            "duplicates_blocked": duplicates_blocked,
            "server_time": now.isoformat() + "Z",
        }
    ), 200
