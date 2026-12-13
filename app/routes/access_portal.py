from datetime import datetime
from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from app.extensions import db
from app.models import (
    ActivityRecord,
    Appointment,
    DeliveryAcknowledgement,
    Device,
    DeviceEvent,
    DeviceReading,
    DeviceReassignmentLog,
    EmergencyAlert,
    HealthRecord,
    InjuryRecord,
    Medicine,
    MedicineSchedule,
    NetworkEvent,
    Patient,
    PatientAllergy,
    PatientDiagnosis,
    TransmissionQueueItem,
)
from app.services.activity_service import summarize_patient_activity
from app.services.auth_service import can_access_patient, get_accessible_patients, resolve_active_patient
from app.services.privops_service import log_access

access_bp = Blueprint("access_portal", __name__)


def _lookup_patient_by_code_or_id(query_val: str) -> Patient | None:
    q = (query_val or "").strip()
    if not q:
        return None
    pat = Patient.query.filter(db.func.upper(Patient.patient_code) == q.upper()).first()
    if pat:
        return pat
    if q.isdigit():
        return db.session.get(Patient, int(q))
    if q.upper().startswith("PAT-") and q[4:].isdigit():
        return db.session.get(Patient, int(q[4:]))
    if q.upper().startswith("CAL-PAT-") and q[8:].isdigit():
        pid_cand = int(q[8:]) - 1000
        if pid_cand > 0:
            return db.session.get(Patient, pid_cand)
    return None


def _lookup_device_by_code_or_uid(query_val: str) -> Device | None:
    q = (query_val or "").strip().upper()
    if not q:
        return None
    dev = Device.query.filter(db.func.upper(Device.device_code) == q).first()
    if dev:
        return dev
    return Device.query.filter(db.func.upper(Device.device_uid) == q).first()


def _can_access_device(user, device: Device) -> bool:
    if not user or not user.is_authenticated or not device:
        return False
    if user.role == "admin":
        return True
    if device.patient_id:
        return can_access_patient(user, device.patient_id)
    return user.role in ("doctor", "caregiver")


def _build_medical_timeline(diagnoses, injuries, medicines, health_history, appointments, emergencies) -> list[dict]:
    events = []
    for d in diagnoses:
        ts = d.diagnosis_date.isoformat() if d.diagnosis_date else (d.created_at.strftime("%Y-%m-%d") if d.created_at else "")
        events.append({
            "timestamp": f"{ts} 09:00",
            "category": "Diagnosis / Condition",
            "title": f"{d.disease_name} ({d.status})",
            "details": d.treatment_summary or d.hospitalization_info or d.notes or "Diagnosed condition",
        })
    for inj in injuries:
        ts = inj.injury_date.isoformat() if inj.injury_date else ""
        events.append({
            "timestamp": f"{ts} 10:00",
            "category": "Injury / History",
            "title": inj.title,
            "details": inj.treatment_summary if hasattr(inj, "treatment_summary") else (inj.treatment_info or inj.description),
        })
    for m in medicines:
        ts = m.start_date.isoformat() if m.start_date else (m.created_at.strftime("%Y-%m-%d") if m.created_at else "")
        events.append({
            "timestamp": f"{ts} 08:00",
            "category": "Medication",
            "title": f"{m.name} — {m.dosage}",
            "details": f"{m.frequency} ({m.food_instructions or 'Standard'})",
        })
    for h in health_history[:10]:
        ts = h.recorded_at.strftime("%Y-%m-%d %H:%M") if h.recorded_at else ""
        val_str = f"{h.value_primary}/{h.value_secondary}" if h.value_secondary is not None else f"{h.value_primary}"
        events.append({
            "timestamp": ts,
            "category": "Health Reading",
            "title": f"{h.parameter_type.replace('_', ' ').title()}: {val_str} {h.unit or ''}",
            "details": h.notes or h.source,
        })
    for a in appointments:
        ts = f"{a.appointment_date.isoformat()} {a.appointment_time.strftime('%H:%M') if a.appointment_time else '00:00'}"
        events.append({
            "timestamp": ts,
            "category": "Appointment",
            "title": f"Dr. {a.doctor_name} ({a.status})",
            "details": f"{a.hospital_or_clinic} — {a.notes or ''}",
        })
    for em in emergencies:
        ts = em.created_at.strftime("%Y-%m-%d %H:%M") if em.created_at else ""
        events.append({
            "timestamp": ts,
            "category": f"Alert ({em.severity})",
            "title": em.alert_type.replace("_", " ").title(),
            "details": em.message,
        })
    events.sort(key=lambda e: e["timestamp"], reverse=True)
    return events[:30]


def _build_patient_dossier(patient: Patient) -> dict:
    def _latest(ptype: str):
        return (
            HealthRecord.query.filter_by(patient_id=patient.id, parameter_type=ptype)
            .order_by(HealthRecord.recorded_at.desc())
            .first()
        )

    vitals = {
        "heart_rate": _latest("heart_rate"),
        "blood_pressure": _latest("blood_pressure"),
        "spo2": _latest("spo2"),
        "temperature": _latest("temperature"),
        "glucose_fasting": _latest("blood_glucose_fasting"),
        "glucose_post": _latest("blood_glucose_post_meal"),
    }
    health_history = (
        HealthRecord.query.filter_by(patient_id=patient.id)
        .order_by(HealthRecord.recorded_at.desc())
        .limit(20)
        .all()
    )
    hr_series = (
        HealthRecord.query.filter_by(patient_id=patient.id, parameter_type="heart_rate")
        .order_by(HealthRecord.recorded_at.desc())
        .limit(10)
        .all()
    )[::-1]

    diagnoses = PatientDiagnosis.query.filter_by(patient_id=patient.id).order_by(PatientDiagnosis.diagnosis_date.desc()).all()
    allergies = PatientAllergy.query.filter_by(patient_id=patient.id).order_by(PatientAllergy.recorded_at.desc()).all()
    injuries = InjuryRecord.query.filter_by(patient_id=patient.id).order_by(InjuryRecord.injury_date.desc()).all()
    medicines = Medicine.query.filter_by(patient_id=patient.id).order_by(Medicine.created_at.desc()).all()
    schedules = MedicineSchedule.query.filter_by(patient_id=patient.id).order_by(MedicineSchedule.scheduled_datetime.desc()).limit(15).all()
    appointments = Appointment.query.filter_by(patient_id=patient.id).order_by(Appointment.appointment_date.desc()).all()

    activity_summary = summarize_patient_activity(patient.id)
    activities = ActivityRecord.query.filter_by(patient_id=patient.id).order_by(ActivityRecord.recorded_at.desc()).limit(12).all()
    devices = Device.query.filter_by(patient_id=patient.id).order_by(Device.device_uid.asc()).all()
    device_ids = [d.id for d in devices]
    device_uids = [d.device_uid for d in devices]
    device_events = (
        DeviceEvent.query.filter(
            (DeviceEvent.patient_id == patient.id) | (DeviceEvent.device_id.in_(device_ids) if device_ids else False)
        )
        .order_by(DeviceEvent.created_at.desc())
        .limit(15)
        .all()
    )
    emergencies = EmergencyAlert.query.filter_by(patient_id=patient.id).order_by(EmergencyAlert.created_at.desc()).limit(15).all()

    q_filter = TransmissionQueueItem.patient_id == patient.id
    if device_uids:
        q_filter = q_filter | TransmissionQueueItem.device_uid.in_(device_uids)
    wins_items = TransmissionQueueItem.query.filter(q_filter).order_by(TransmissionQueueItem.priority_rank.asc(), TransmissionQueueItem.created_at.desc()).all()
    pending_wins = [i for i in wins_items if i.status != "acknowledged"]
    acked_wins = [i for i in wins_items if i.status == "acknowledged"]
    interrupted_wins = [i for i in wins_items if i.retry_count > 0 or i.attempts > 1 or i.last_error]
    prio_counts = {f"P{r}": sum(1 for i in wins_items if i.priority_rank == r) for r in range(5)}

    ack_uids = [i.record_uid for i in wins_items]
    acks = (
        DeliveryAcknowledgement.query.filter(DeliveryAcknowledgement.record_uid.in_(ack_uids))
        .order_by(DeliveryAcknowledgement.server_received_at.desc())
        .limit(20)
        .all()
        if ack_uids
        else []
    )
    net_events = (
        NetworkEvent.query.filter(NetworkEvent.device_uid.in_(device_uids))
        .order_by(NetworkEvent.created_at.desc())
        .limit(15)
        .all()
        if device_uids
        else NetworkEvent.query.order_by(NetworkEvent.created_at.desc()).limit(10).all()
    )

    medical_timeline = _build_medical_timeline(diagnoses, injuries, medicines, health_history, appointments, emergencies)

    return {
        "patient": patient,
        "vitals": vitals,
        "health_history": health_history,
        "hr_chart": {
            "labels": [r.recorded_at.strftime("%b %d %H:%M") for r in hr_series],
            "series": [r.value_primary for r in hr_series],
        },
        "diagnoses": diagnoses,
        "allergies": allergies,
        "injuries": injuries,
        "medicines": medicines,
        "schedules": schedules,
        "appointments": appointments,
        "activity_summary": activity_summary,
        "activities": activities,
        "devices": devices,
        "device_events": device_events,
        "emergencies": emergencies,
        "medical_timeline": medical_timeline,
        "wins": {
            "all": wins_items,
            "pending": pending_wins,
            "acked": acked_wins,
            "interrupted": interrupted_wins,
            "prio_counts": prio_counts,
            "acks": acks,
            "net_events": net_events,
        },
    }


def build_serializable_patient_dossier(patient: Patient) -> dict:
    """Return full JSON-safe patient dossier for offline AES-256-GCM IndexedDB caching."""
    d = _build_patient_dossier(patient)
    return {
        "patient": patient.to_dict(),
        "vitals": {k: (v.to_dict() if v else None) for k, v in d["vitals"].items()},
        "health_history": [r.to_dict() for r in d["health_history"]],
        "diagnoses": [x.to_dict() for x in d["diagnoses"]],
        "allergies": [a.to_dict() for a in d["allergies"]],
        "injuries": [i.to_dict() for i in d["injuries"]],
        "medicines": [m.to_dict() for m in d["medicines"]],
        "schedules": [s.to_dict() for s in d["schedules"]],
        "appointments": [a.to_dict() for a in d["appointments"]],
        "devices": [dev.to_dict() for dev in d["devices"]],
        "device_events": [ev.to_dict() for ev in d["device_events"]],
        "emergencies": [em.to_dict() for em in d["emergencies"]],
        "medical_timeline": d["medical_timeline"],
        "wins_summary": {
            "pending_count": len(d["wins"]["pending"]),
            "acked_count": len(d["wins"]["acked"]),
            "prio_counts": d["wins"]["prio_counts"],
        },
    }


def _build_device_dossier(device: Device) -> dict:
    telemetry = DeviceReading.query.filter_by(device_id=device.id).order_by(DeviceReading.recorded_at.desc()).limit(20).all()
    faults = DeviceEvent.query.filter_by(device_id=device.id).order_by(DeviceEvent.created_at.desc()).limit(15).all()
    wins_history = TransmissionQueueItem.query.filter_by(device_uid=device.device_uid).order_by(TransmissionQueueItem.created_at.desc()).limit(20).all()
    reassignments = DeviceReassignmentLog.query.filter_by(device_id=device.id).order_by(DeviceReassignmentLog.created_at.desc()).limit(10).all()
    return {
        "device": device,
        "telemetry": telemetry,
        "faults": faults,
        "wins_history": wins_history,
        "reassignments": reassignments,
    }


@access_bp.route("/doctor-access", methods=["GET", "POST"])
@login_required
def doctor_access():
    active_patient = resolve_active_patient(current_user)
    accessible_patients = get_accessible_patients(current_user)
    all_assignable_patients = Patient.query.order_by(Patient.id.asc()).all() if current_user.role == "admin" else accessible_patients

    patient_query = (request.values.get("patient_id") or "").strip()
    device_query = (request.values.get("device_id") or "").strip()

    patient_dossier = None
    device_dossier = None
    access_error = None
    http_status = 200

    # Authorized Clinical Record Entry (Diagnosis / Allergy)
    if request.method == "POST" and request.form.get("action") in ("add_diagnosis", "add_allergy"):
        target_pid = request.form.get("target_patient_id", type=int)
        pat = db.session.get(Patient, target_pid) if target_pid else None
        if not pat or not can_access_patient(current_user, pat.id) or current_user.role not in ("admin", "doctor", "caregiver"):
            flash("Access denied. Only authorized clinicians can record diagnoses or allergies.", "danger")
            http_status = 403
        elif request.form.get("action") == "add_diagnosis":
            dname = (request.form.get("disease_name") or "").strip()
            if dname:
                raw_date = request.form.get("diagnosis_date")
                d_date = datetime.strptime(raw_date, "%Y-%m-%d").date() if raw_date else None
                db.session.add(
                    PatientDiagnosis(
                        patient_id=pat.id,
                        disease_name=dname,
                        condition_type=(request.form.get("condition_type") or "diagnosis").strip(),
                        diagnosis_date=d_date,
                        severity=(request.form.get("severity") or "moderate").strip(),
                        status=(request.form.get("status") or "active").strip(),
                        diagnosed_by=current_user.full_name,
                        treatment_summary=(request.form.get("treatment_summary") or "").strip() or None,
                        hospitalization_info=(request.form.get("hospitalization_info") or "").strip() or None,
                        is_simulated=pat.is_synthetic,
                    )
                )
                db.session.commit()
                log_access(current_user, "add_diagnosis", f"patient:{pat.patient_code}", "allowed", patient_id=pat.id)
                flash(f"Diagnosis '{dname}' added cleanly.", "success")
            patient_query = pat.patient_code or str(pat.id)
        elif request.form.get("action") == "add_allergy":
            allergen = (request.form.get("allergen") or "").strip()
            if allergen:
                db.session.add(
                    PatientAllergy(
                        patient_id=pat.id,
                        allergen=allergen,
                        reaction=(request.form.get("reaction") or "Reported reaction").strip(),
                        severity=(request.form.get("severity") or "moderate").strip(),
                        is_simulated=pat.is_synthetic,
                    )
                )
                db.session.commit()
                log_access(current_user, "add_allergy", f"patient:{pat.patient_code}", "allowed", patient_id=pat.id)
                flash(f"Allergy '{allergen}' recorded.", "success")
            patient_query = pat.patient_code or str(pat.id)

    # Authorized Device Reassignment Action (Doctor / Admin)
    elif request.method == "POST" and request.form.get("action") == "reassign_device":
        dev_id = request.form.get("dev_db_id", type=int)
        new_pid = request.form.get("new_patient_id", type=int)
        reason = (request.form.get("reason") or "Authorized reassignment via Device Access").strip()
        dev = db.session.get(Device, dev_id) if dev_id else None
        if not dev:
            flash("Device not found.", "danger")
        elif current_user.role not in ("admin", "doctor"):
            log_access(current_user, "device_reassign_denied", f"device:{dev.device_code or dev.device_uid}", "denied")
            flash("Access denied. Only administrators or doctors can reassign devices.", "danger")
            http_status = 403
        elif new_pid and not can_access_patient(current_user, new_pid):
            log_access(current_user, "device_reassign_denied", f"device:{dev.device_code or dev.device_uid}", "denied", patient_id=new_pid)
            flash("Access denied. You are not authorized to assign devices to that patient.", "danger")
            http_status = 403
        else:
            old_pid = dev.patient_id
            dev.patient_id = new_pid or None
            relog = DeviceReassignmentLog(
                device_id=dev.id,
                device_code=dev.device_code,
                device_uid=dev.device_uid,
                from_patient_id=old_pid,
                to_patient_id=dev.patient_id,
                reassigned_by_user_id=current_user.id,
                reason=reason[:250],
            )
            db.session.add(relog)
            db.session.commit()
            log_access(
                current_user,
                "device_reassigned",
                f"device:{dev.device_code or dev.device_uid}",
                "allowed",
                patient_id=dev.patient_id,
                details=f"from={old_pid} to={dev.patient_id} ({reason})",
            )
            flash(f"Device {dev.device_code or dev.device_uid} reassigned cleanly; permanent Device ID preserved.", "success")
            device_query = dev.device_code or dev.device_uid

    # Handle Patient ID search through PRIVOPS authorization BEFORE revealing any data
    if patient_query:
        target_pat = _lookup_patient_by_code_or_id(patient_query)
        if not target_pat:
            log_access(
                current_user,
                action="patient_search_not_found",
                resource=f"patient_query:{patient_query}",
                status="denied",
                details="Patient ID not found",
            )
            access_error = f"Patient ID '{patient_query}' not found."
            http_status = 404
        elif current_user.role not in ("doctor", "caregiver", "admin", "patient") or not can_access_patient(current_user, target_pat.id):
            log_access(
                current_user,
                action="doctor_patient_access_denied",
                resource=f"patient:{target_pat.patient_code or target_pat.id}",
                status="denied",
                patient_id=target_pat.id,
                details="PRIVOPS blocked unauthorized patient record search",
            )
            access_error = "Access denied. You are not authorized to view this patient's information."
            http_status = 403
        else:
            log_access(
                current_user,
                action="doctor_patient_access",
                resource=f"patient:{target_pat.patient_code or target_pat.id}",
                status="allowed",
                patient_id=target_pat.id,
                details=f"Full clinical dossier viewed via search ({patient_query})",
            )
            patient_dossier = _build_patient_dossier(target_pat)

    # Handle Device ID search through PRIVOPS authorization
    if device_query:
        target_dev = _lookup_device_by_code_or_uid(device_query)
        if not target_dev:
            log_access(
                current_user,
                action="device_search_not_found",
                resource=f"device_query:{device_query}",
                status="denied",
                details="Device ID not found",
            )
            access_error = f"Device ID '{device_query}' not found."
            http_status = 404
        elif not _can_access_device(current_user, target_dev):
            log_access(
                current_user,
                action="device_access_denied",
                resource=f"device:{target_dev.device_code or target_dev.device_uid}",
                status="denied",
                patient_id=target_dev.patient_id,
                details="PRIVOPS blocked unauthorized device search",
            )
            access_error = "Access denied. You are not authorized to view this patient's information."
            http_status = 403
        else:
            log_access(
                current_user,
                action="device_information_access",
                resource=f"device:{target_dev.device_code or target_dev.device_uid}",
                status="allowed",
                patient_id=target_dev.patient_id,
                details=f"Device dossier accessed ({device_query})",
            )
            device_dossier = _build_device_dossier(target_dev)

    return (
        render_template(
            "doctor_access.html",
            patient=active_patient,
            accessible_patients=accessible_patients,
            all_assignable_patients=all_assignable_patients,
            patient_query=patient_query,
            device_query=device_query,
            patient_dossier=patient_dossier,
            device_dossier=device_dossier,
            access_error=access_error,
        ),
        http_status,
    )


@access_bp.route("/api/access/patient/<string:patient_code>", methods=["GET"])
@login_required
def api_lookup_patient(patient_code: str):
    pat = _lookup_patient_by_code_or_id(patient_code)
    if not pat:
        log_access(current_user, "api_patient_search", f"patient:{patient_code}", "denied", details="Not found")
        return jsonify({"error": f"Patient ID '{patient_code}' not found."}), 404
    if not can_access_patient(current_user, pat.id):
        log_access(current_user, "api_patient_access_denied", f"patient:{pat.patient_code}", "denied", patient_id=pat.id)
        return jsonify({"error": "Access denied. You are not authorized to view this patient's information."}), 403
    log_access(current_user, "api_patient_access", f"patient:{pat.patient_code}", "allowed", patient_id=pat.id)
    return jsonify(build_serializable_patient_dossier(pat)), 200


@access_bp.route("/api/access/device/<string:device_code>", methods=["GET"])
@login_required
def api_lookup_device(device_code: str):
    dev = _lookup_device_by_code_or_uid(device_code)
    if not dev:
        log_access(current_user, "api_device_search", f"device:{device_code}", "denied", details="Not found")
        return jsonify({"error": f"Device ID '{device_code}' not found."}), 404
    if not _can_access_device(current_user, dev):
        log_access(current_user, "api_device_access_denied", f"device:{dev.device_code or dev.device_uid}", "denied", patient_id=dev.patient_id)
        return jsonify({"error": "Access denied. You are not authorized to view this device's information."}), 403
    log_access(current_user, "api_device_access", f"device:{dev.device_code or dev.device_uid}", "allowed", patient_id=dev.patient_id)
    dossier = _build_device_dossier(dev)
    return jsonify({
        "device": dev.to_dict(),
        "assigned_patient_code": dev.patient.patient_code if dev.patient else None,
        "telemetry_count": len(dossier["telemetry"]),
        "fault_count": len(dossier["faults"]),
        "reassignments": [r.to_dict() for r in dossier["reassignments"]],
    }), 200
