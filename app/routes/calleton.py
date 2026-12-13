import io
import json
import os
import uuid
from PIL import Image
from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, send_file
from flask_login import login_required, current_user
from app.extensions import csrf, db
from app.models import (
    Device,
    DeviceEvent,
    EmergencyAlert,
    TransmissionQueueItem,
    DeliveryAcknowledgement,
    AccessLog,
    NetworkEvent,
    SimulationRun,
    Patient,
    PrivopsTestReport,
)
from app.services.auth_service import resolve_active_patient, get_accessible_patients
from app.services.privops_service import ROLE_PERMISSIONS, log_access
from app.services.privops_privacy_service import (
    DEFAULT_SYNTHETIC_SAMPLE,
    clear_temporary_privops_data,
    decrypt_aes256_gcm_bytes,
    decrypt_text_aes256_gcm,
    process_photo_privacy_lab,
    run_text_privacy_lab,
)
from app.services.calleton_service import trigger_local_emergency
from app.wins.storage import enqueue_record, package_routine_records
from app.wins.simulator import NetworkSimulator
from app.wins.engine import WinsEngine, WinsServerReceiver
from app.wins.scheduler import WinsScheduler
from app.wins.benchmark import run_comparison_benchmark, build_workload_from_queue_items

calleton_bp = Blueprint("calleton", __name__)


def _build_wins_context():
    pending_items = TransmissionQueueItem.query.filter(
        TransmissionQueueItem.status != "acknowledged"
    ).all()
    # Annotate live scheduler score & reason for transparency
    scored_queue = []
    for item in pending_items:
        sc, reason = WinsScheduler.score_item(item)
        scored_queue.append({
            "item": item,
            "score": sc,
            "reason": item.selection_reason or reason,
        })
    scored_queue.sort(key=lambda x: x["score"], reverse=True)

    acked_items = (
        TransmissionQueueItem.query.filter_by(status="acknowledged")
        .order_by(TransmissionQueueItem.acknowledged_at.desc())
        .limit(20)
        .all()
    )
    acks = DeliveryAcknowledgement.query.order_by(DeliveryAcknowledgement.server_received_at.desc()).limit(20).all()
    events = NetworkEvent.query.order_by(NetworkEvent.created_at.desc()).limit(25).all()
    preemption_events = (
        NetworkEvent.query.filter_by(event_type="preemption")
        .order_by(NetworkEvent.created_at.desc())
        .limit(10)
        .all()
    )
    devices = Device.query.order_by(Device.device_uid.asc()).all()
    device_comm = []
    for d in devices:
        dev_pending = TransmissionQueueItem.query.filter(
            TransmissionQueueItem.device_uid == d.device_uid,
            TransmissionQueueItem.status != "acknowledged",
        ).count()
        dev_acked = TransmissionQueueItem.query.filter_by(
            device_uid=d.device_uid,
            status="acknowledged",
        ).count()
        device_comm.append({
            "device": d,
            "pending": dev_pending,
            "acknowledged": dev_acked,
        })

    total_retries = sum(i.retry_count for i in TransmissionQueueItem.query.all())
    failed_attempts = sum(1 for i in pending_items if i.last_error)
    dups_blocked = sum(a.duplicate_attempts_blocked for a in DeliveryAcknowledgement.query.all())
    last_ack = acks[0].server_received_at if acks else None

    return {
        "scored_queue": scored_queue,
        "acked_items": acked_items,
        "acks": acks,
        "events": events,
        "preemption_events": preemption_events,
        "device_comm": device_comm,
        "summary": {
            "pending_count": len(pending_items),
            "acked_count": TransmissionQueueItem.query.filter_by(status="acknowledged").count(),
            "failed_count": failed_attempts,
            "retry_count": total_retries,
            "duplicates_blocked": dups_blocked,
            "last_sync": last_ack,
            "active_emergencies": EmergencyAlert.query.filter_by(remote_delivery_status="pending").count(),
        },
        "scenarios": NetworkSimulator.SCENARIOS,
    }


@calleton_bp.route("/wins", methods=["GET", "POST"])
@login_required
def wins_dashboard():
    patient = resolve_active_patient(current_user)
    accessible_patients = get_accessible_patients(current_user)

    if request.method == "POST":
        action = request.form.get("action")
        target_patient = patient or Patient.query.first()
        dev = Device.query.filter_by(patient_id=target_patient.id).first() if target_patient else Device.query.first()
        dev_uid = dev.device_uid if dev else "EXO-001"

        if action == "buffer_offline":
            # A1 + A7: Simulate collecting offline records when internet is unavailable
            for idx, (rtype, prio, payload) in enumerate([
                ("health_reading", "P2", {"hr": 79, "spo2": 97.5, "temp_c": 36.8, "simulated": True}),
                ("activity_summary", "P3", {"activity": "walking", "steps": 340, "duration_min": 5}),
                ("historical_batch", "P4", {"archive_block": idx_tag() if False else "gait_log", "bytes": 420}),
                ("health_reading", "P2", {"hr": 81, "spo2": 97.0, "temp_c": 36.9, "simulated": True}),
            ]):
                enqueue_record(
                    device_uid=dev_uid,
                    device_id=dev.id if dev else None,
                    patient_id=target_patient.id if target_patient else None,
                    record_type=rtype,
                    priority=prio,
                    payload=payload,
                    deadline_seconds=120 if prio == "P2" else None,
                )
            summary_pkt = package_routine_records(dev_uid, min_batch=4)
            db.session.add(
                NetworkEvent(
                    session_id="offline",
                    event_type="window_closed",
                    device_uid=dev_uid,
                    details="Offline collection: queued 4 routine records" + (f" + smart summary {summary_pkt.record_uid}." if summary_pkt else "."),
                )
            )
            db.session.commit()
            flash("Queued offline records in local SQLite storage (including smart summary package).", "info")

        elif action == "trigger_emergency" and target_patient:
            trigger_local_emergency(
                patient=target_patient,
                alert_type="manual_sos",
                message="Simulated Critical Patient Emergency (P0) queued via WINS",
                reason="Operator-triggered P0 emergency demonstration",
                device=dev,
                severity="P0",
                is_simulated=True,
            )
            flash("P0 Local Emergency triggered and queued at top priority in WINS.", "danger")

        elif action == "run_preemption_demo" and target_patient:
            # Queue a multi-chunk routine P4 record first, start transmission, inject P0 mid-stream!
            enqueue_record(
                device_uid=dev_uid,
                device_id=dev.id if dev else None,
                patient_id=target_patient.id,
                record_type="historical_batch",
                priority="P4",
                payload={"archive": "large_routine_gait_telemetry_" + ("X" * 420)},
            )
            net = NetworkSimulator(seed=7, scenario="emergency_preemption", total_duration_s=30.0)
            net.set_manual_connection(True)
            engine = WinsEngine(initial_kbps=16.0)
            injected = {"done": False}

            def inject_p0_mid_chunk(chunk_idx: int):
                if chunk_idx == 1 and not injected["done"]:
                    injected["done"] = True
                    trigger_local_emergency(
                        patient=target_patient,
                        alert_type="critical_vitals",
                        message="Mid-Window Emergency (SpO2 dropped to 85% - Simulated)",
                        reason="Simulated emergency arriving during routine P4 chunk transfer",
                        device=dev,
                        severity="P0",
                        is_simulated=True,
                    )

            stats = engine.run_transmission_cycle(
                network=net,
                session_id=f"preempt-{uuid.uuid4().hex[:6]}",
                max_chunks=25,
                mid_cycle_callback=inject_p0_mid_chunk,
            )
            flash(
                f"Preemption demo complete: {stats['preemptions']} preemption(s), {len(stats['acknowledged'])} record(s) acknowledged at {stats['observed_kbps']} kbps.",
                "success",
            )

        elif action == "run_window_sync":
            seed = request.form.get("seed", type=int) or 42
            scenario = request.form.get("scenario") or "short_windows"
            net = NetworkSimulator(seed=seed, scenario=scenario, total_duration_s=25.0)
            net.set_manual_connection(True)
            engine = WinsEngine(initial_kbps=22.0)
            stats = engine.run_transmission_cycle(
                network=net,
                session_id=f"sync-{uuid.uuid4().hex[:6]}",
                max_chunks=35,
            )
            flash(
                f"Adaptive sync ({scenario}, seed={seed}): {len(stats['acknowledged'])} acknowledged, {stats['failed_or_lost_acks']} retry/lost-ACK, {stats['duplicates_blocked']} duplicates blocked.",
                "success",
            )

        elif action == "test_duplicate_ack":
            last_ack = DeliveryAcknowledgement.query.order_by(DeliveryAcknowledgement.server_received_at.desc()).first()
            if last_ack:
                res = WinsServerReceiver.receive_record(
                    record_uid=last_ack.record_uid,
                    device_uid=last_ack.device_uid,
                    record_type=last_ack.record_type,
                    priority=last_ack.priority,
                    received_bytes=last_ack.received_bytes,
                )
                flash(
                    f"Retransmitted {last_ack.record_uid}: server blocked duplicate entry (duplicate_blocked={res['duplicate_blocked']}).",
                    "info",
                )
            else:
                flash("Run a sync first so an acknowledged record exists to test duplicate prevention.", "warning")

        return redirect(url_for("calleton.wins_dashboard"))

    ctx = _build_wins_context()
    return render_template(
        "wins.html",
        patient=patient,
        accessible_patients=accessible_patients,
        **ctx,
    )


@calleton_bp.route("/analytics", methods=["GET", "POST"])
@login_required
def analytics():
    patient = resolve_active_patient(current_user)
    accessible_patients = get_accessible_patients(current_user)

    if request.method == "POST":
        seed = request.form.get("seed", type=int) or 42
        scenario = request.form.get("scenario") or "emergency_preemption"
        use_syn = request.form.get("use_synthetic_queue") == "1"
        custom = None
        if use_syn:
            items = TransmissionQueueItem.query.filter_by(is_synthetic=True).order_by(TransmissionQueueItem.created_at.asc()).limit(80).all()
            if len(items) >= 3:
                custom = build_workload_from_queue_items(items)
        results = run_comparison_benchmark(seed=seed, scenario=scenario, custom_workload=custom)
        run_row = SimulationRun(
            seed=seed,
            scenario_name=results["scenario"],
            results_json=json.dumps(results),
        )
        db.session.add(run_row)
        db.session.commit()
        flash(f"Executed reproducible comparison (scenario={results['scenario']}, seed={seed}).", "success")
        return redirect(url_for("calleton.analytics"))

    latest_run = SimulationRun.query.order_by(SimulationRun.created_at.desc()).first()
    if not latest_run:
        results = run_comparison_benchmark(seed=42, scenario="emergency_preemption")
        latest_run = SimulationRun(seed=42, scenario_name="emergency_preemption", results_json=json.dumps(results))
        db.session.add(latest_run)
        db.session.commit()

    recent_runs = SimulationRun.query.order_by(SimulationRun.created_at.desc()).limit(10).all()

    return render_template(
        "analytics.html",
        patient=patient,
        accessible_patients=accessible_patients,
        latest_run=latest_run,
        results=latest_run.get_results(),
        recent_runs=recent_runs,
        scenarios=NetworkSimulator.SCENARIOS,
    )


@calleton_bp.route("/privops")
@login_required
def privops():
    patient = resolve_active_patient(current_user)
    accessible_patients = get_accessible_patients(current_user)

    log_access(
        user=current_user,
        action="view_privops_security",
        resource="privops",
        status="allowed",
        patient_id=patient.id if patient else None,
    )

    if current_user.role == "admin":
        access_logs = AccessLog.query.order_by(AccessLog.created_at.desc()).limit(60).all()
    else:
        access_logs = (
            AccessLog.query.filter_by(user_id=current_user.id)
            .order_by(AccessLog.created_at.desc())
            .limit(40)
            .all()
        )

    security_events = (
        AccessLog.query.filter_by(status="denied")
        .order_by(AccessLog.created_at.desc())
        .limit(25)
        .all()
    )
    device_auth_logs = [
        l for l in access_logs
        if any(k in (l.action or "") for k in ("device", "replay"))
    ]
    crypto_logs = [
        l for l in access_logs
        if any(k in (l.action or "") for k in ("encrypt", "decrypt", "privops_manual", "privops_photo"))
    ]
    devices = Device.query.order_by(Device.device_uid.asc()).all()
    if current_user.role == "admin":
        privops_reports = PrivopsTestReport.query.order_by(PrivopsTestReport.created_at.desc()).limit(25).all()
    else:
        privops_reports = PrivopsTestReport.query.filter_by(user_id=current_user.id).order_by(PrivopsTestReport.created_at.desc()).limit(20).all()

    return render_template(
        "privops.html",
        patient=patient,
        accessible_patients=accessible_patients,
        role_permissions=ROLE_PERMISSIONS,
        access_logs=access_logs,
        security_events=security_events,
        device_auth_logs=device_auth_logs,
        crypto_logs=crypto_logs,
        devices=devices,
        privops_reports=privops_reports,
        default_sample=DEFAULT_SYNTHETIC_SAMPLE,
    )


@calleton_bp.route("/api/privops/text-test", methods=["POST"])
@csrf.exempt
@login_required
def api_privops_text_test():
    data = request.get_json(silent=True) or {}
    mode = "encrypt" if data.get("mode") == "encrypt" else "mask"
    structured = {
        "full_name": data.get("full_name", ""),
        "phone_number": data.get("phone_number", ""),
        "email": data.get("email", ""),
        "home_address": data.get("home_address", ""),
        "patient_code": data.get("patient_code", ""),
        "date_of_birth": data.get("date_of_birth", ""),
    }
    free_text = data.get("custom_text", "")
    report, analysis = run_text_privacy_lab(current_user, structured, free_text, mode=mode)
    return jsonify({
        "report": report.to_dict(),
        "analysis": {
            "original_text": analysis["original_text"],
            "detected_fields": analysis["detected_fields"],
            "detected_count": analysis["detected_count"],
            "risk_level": analysis["risk_level"],
            "masked_text": analysis["masked_text"],
        },
        "ciphertext": report.ciphertext_b64,
    }), 201


@calleton_bp.route("/api/privops/decrypt-text", methods=["POST"])
@csrf.exempt
@login_required
def api_privops_decrypt_text():
    data = request.get_json(silent=True) or {}
    report_uid = (data.get("report_uid") or "").strip()
    ciphertext = (data.get("ciphertext") or "").strip()
    report = PrivopsTestReport.query.filter_by(report_uid=report_uid).first() if report_uid else None

    if report:
        if current_user.role != "admin" and report.user_id != current_user.id:
            log_access(current_user, "privops_decrypt_denied", f"report:{report.report_uid}", "denied")
            return jsonify({"error": "Access denied for this encrypted report."}), 403
        ciphertext = report.ciphertext_b64 or ciphertext

    if not ciphertext:
        return jsonify({"error": "No encrypted ciphertext available to decrypt."}), 400

    try:
        plaintext = decrypt_text_aes256_gcm(ciphertext)
    except Exception as exc:
        log_access(current_user, "privops_decrypt_failed", f"report:{report_uid or 'inline'}", "denied", details=str(exc))
        return jsonify({"error": "Decryption failed: invalid or tampered ciphertext."}), 400

    log_access(current_user, "privops_decrypt_text", f"report:{report_uid or 'inline'}", "allowed", details="Authorized AES-256-GCM decryption test")
    return jsonify({"plaintext": plaintext, "encryption": "AES-256-GCM Verified"}), 200


@calleton_bp.route("/api/privops/photo-test", methods=["POST"])
@csrf.exempt
@login_required
def api_privops_photo_test():
    file = request.files.get("photo")
    if not file:
        return jsonify({"error": "Please upload a valid PNG, JPG, or WEBP image."}), 400
    raw = file.read()
    if not raw or len(raw) > 8 * 1024 * 1024:
        return jsonify({"error": "Image must be between 1 byte and 8 MB."}), 400

    regions = []
    if request.form.get("regions_json"):
        try:
            parsed_regs = json.loads(request.form.get("regions_json"))
            if isinstance(parsed_regs, list):
                regions = parsed_regs
        except ValueError:
            pass

    manual_region = None
    if not regions and all(request.form.get(k) not in (None, "") for k in ("region_x", "region_y", "region_w", "region_h")):
        manual_region = {
            "x": request.form.get("region_x"),
            "y": request.form.get("region_y"),
            "w": request.form.get("region_w"),
            "h": request.form.get("region_h"),
        }

    try:
        report = process_photo_privacy_lab(current_user, raw, manual_region=manual_region, regions=regions)
    except Exception as exc:
        return jsonify({"error": f"Invalid image file: {exc}"}), 400

    return jsonify({
        "report": report.to_dict(),
        "original_url": url_for("calleton.api_privops_photo_asset", report_uid=report.report_uid, kind="original"),
        "redacted_url": url_for("calleton.api_privops_photo_asset", report_uid=report.report_uid, kind="redacted"),
        "verify_encrypted_url": url_for("calleton.api_privops_photo_asset", report_uid=report.report_uid, kind="encrypted_verify"),
        "decrypt_url": url_for("calleton.api_privops_photo_asset", report_uid=report.report_uid, kind="decrypt"),
    }), 201


@calleton_bp.route("/api/privops/photo/<string:report_uid>/<string:kind>", methods=["GET"])
@login_required
def api_privops_photo_asset(report_uid: str, kind: str):
    report = PrivopsTestReport.query.filter_by(report_uid=report_uid).first()
    if not report:
        return jsonify({"error": "Photo test report not found."}), 404
    if current_user.role != "admin" and report.user_id != current_user.id:
        log_access(current_user, "privops_photo_access_denied", f"photo:{report_uid}", "denied")
        return jsonify({"error": "Access denied."}), 403

    if kind == "original" and report.original_image_path and os.path.isfile(report.original_image_path):
        resp = send_file(report.original_image_path, mimetype="image/png")
        resp.headers["Cache-Control"] = "no-store, private, max-age=0"
        return resp
    if kind == "redacted" and report.redacted_image_path and os.path.isfile(report.redacted_image_path):
        resp = send_file(report.redacted_image_path, mimetype="image/png")
        resp.headers["Cache-Control"] = "no-store, private, max-age=0"
        return resp
    if kind == "encrypted_verify" and report.encrypted_file_path and os.path.isfile(report.encrypted_file_path):
        with open(report.encrypted_file_path, "rb") as f:
            enc_bytes = f.read()
        viewable_as_image = False
        try:
            Image.open(io.BytesIO(enc_bytes)).verify()
            viewable_as_image = True
        except Exception:
            viewable_as_image = False
        return jsonify({
            "report_uid": report_uid,
            "encrypted_bytes": len(enc_bytes),
            "viewable_as_image": viewable_as_image,
            "hex_preview": enc_bytes[:24].hex(),
            "message": "Confirmed: Encrypted file cannot be viewed as an image." if not viewable_as_image else "Warning",
        }), 200
    if kind == "decrypt" and report.encrypted_file_path and os.path.isfile(report.encrypted_file_path):
        if current_user.role not in ("admin", "doctor", "caregiver") and report.user_id != current_user.id:
            return jsonify({"error": "Unauthorized decryption."}), 403
        with open(report.encrypted_file_path, "rb") as f:
            enc_bytes = f.read()
        raw_png = decrypt_aes256_gcm_bytes(enc_bytes, aad=report_uid.encode("utf-8"))
        log_access(current_user, "privops_photo_decrypt", f"photo:{report_uid}", "allowed", details="Authorized photo decryption preview")
        resp = send_file(io.BytesIO(raw_png), mimetype="image/png")
        resp.headers["Cache-Control"] = "no-store, private, max-age=0"
        return resp

    return jsonify({"error": "Asset unavailable."}), 404


@calleton_bp.route("/api/privops/clear-temp", methods=["POST"])
@csrf.exempt
@login_required
def api_privops_clear_temp():
    res = clear_temporary_privops_data(current_user)
    return jsonify({"message": f"Cleared {res['cleared_reports']} temporary PRIVOPS test report(s) and temp image files.", **res}), 200

