from flask import request, has_request_context
from app.extensions import db
from app.models import Device, AccessLog


ROLE_PERMISSIONS = {
    "doctor": [
        "View assigned patient profiles & health history",
        "Log & review clinical notes, injuries, and appointments",
        "Acknowledge & review emergency alerts and WINS status",
    ],
    "caregiver": [
        "View assigned patient profiles & vitals",
        "Log manual readings, medicines, and activities",
        "Monitor device battery, faults, and emergency warnings",
    ],
    "patient": [
        "View personal health, activity, medicine, and device dashboards",
        "Enter personal readings and trigger local SOS alerts",
        "Strictly isolated from other patients' private data",
    ],
    "admin": [
        "Manage user accounts, role assignments, and device registration",
        "Inspect PRIVOPS access audit trails and security events",
        "Configure WINS simulation & system status",
    ],
}


def log_access(
    user=None,
    action: str = "view",
    resource: str = "system",
    status: str = "allowed",
    patient_id: int | None = None,
    details: str | None = None,
    user_email: str | None = None,
    user_role: str | None = None,
) -> AccessLog:
    """Record every patient data access, device auth check, or denied attempt."""
    ip_addr = request.remote_addr if has_request_context() else "internal"
    uid = getattr(user, "id", None) if user and getattr(user, "is_authenticated", False) else None
    email = user_email or (getattr(user, "email", None) if uid else None)
    role = user_role or (getattr(user, "role", None) if uid else None)

    entry = AccessLog(
        user_id=uid,
        user_email=email,
        user_role=role,
        patient_id=patient_id,
        action=action[:80],
        resource=resource[:120],
        status=status[:20],
        ip_address=(ip_addr or "")[:64],
        details=(details or "")[:300] or None,
    )
    db.session.add(entry)
    db.session.commit()
    return entry


def validate_device_message(
    device_uid: str | None,
    raw_key: str | None,
    sequence_number: int | None = None,
    requested_patient_id: int | None = None,
) -> tuple[Device | None, str | None, int]:
    """
    PRIVOPS C3 & C6: Authenticate registered device, verify patient ownership,
    and perform sequence-number replay protection.
    Returns (device, error_message, http_status).
    """
    if not device_uid or not raw_key:
        log_access(
            action="device_auth",
            resource=f"device:{device_uid or 'unknown'}",
            status="denied",
            details="Missing device ID or API key",
            user_role="device",
        )
        return None, "Missing device credentials (X-Device-ID and X-Device-Key).", 401

    clean_uid = str(device_uid).strip().upper()
    device = Device.query.filter_by(device_uid=clean_uid).first()
    if not device or not device.verify_api_key(raw_key):
        log_access(
            action="device_auth",
            resource=f"device:{clean_uid}",
            status="denied",
            details="Unregistered device or invalid API key",
            user_role="device",
        )
        return None, "Invalid or unregistered device credentials.", 401

    if not device.is_active:
        log_access(
            action="device_auth",
            resource=f"device:{clean_uid}",
            status="denied",
            patient_id=device.patient_id,
            details="Device is deactivated",
            user_role="device",
        )
        return None, "Device is deactivated.", 403

    if not device.patient_id:
        return None, "Device is not assigned to a patient profile.", 403

    if requested_patient_id is not None and int(requested_patient_id) != device.patient_id:
        log_access(
            action="device_patient_mismatch",
            resource=f"device:{clean_uid}",
            status="denied",
            patient_id=int(requested_patient_id),
            details=f"Device assigned to patient {device.patient_id}, attempted {requested_patient_id}",
            user_role="device",
        )
        return None, "Device is not authorized for the specified patient_id.", 403

    if sequence_number is not None:
        try:
            seq = int(sequence_number)
        except (TypeError, ValueError):
            return None, "sequence_number must be an integer.", 400
        if seq <= (device.last_sequence_number or 0):
            log_access(
                action="replay_detected",
                resource=f"device:{clean_uid}",
                status="denied",
                patient_id=device.patient_id,
                details=f"Stale sequence_number={seq} <= last={device.last_sequence_number}",
                user_role="device",
            )
            return None, f"Replay detected: sequence_number {seq} already processed.", 409
        device.last_sequence_number = seq

    return device, None, 200

