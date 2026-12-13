import json
from app.extensions import db
from app.models.user import utcnow


class DeviceEvent(db.Model):
    __tablename__ = "device_events"

    id = db.Column(db.Integer, primary_key=True)
    device_id = db.Column(db.Integer, db.ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id", ondelete="CASCADE"), nullable=True, index=True)
    event_type = db.Column(db.String(50), nullable=False, index=True)
    # motor_fault, sensor_disconnect, over_temperature, excessive_vibration, low_battery, invalid_reading, info
    severity = db.Column(db.String(20), nullable=False, default="warning")
    description = db.Column(db.Text, nullable=False)
    is_simulated = db.Column(db.Boolean, nullable=False, default=True)
    resolved = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    device = db.relationship("Device", foreign_keys=[device_id])

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "device_id": self.device_id,
            "device_uid": self.device.device_uid if self.device else None,
            "patient_id": self.patient_id,
            "event_type": self.event_type,
            "severity": self.severity,
            "description": self.description,
            "is_simulated": self.is_simulated,
            "resolved": self.resolved,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class EmergencyAlert(db.Model):
    __tablename__ = "emergency_alerts"

    id = db.Column(db.Integer, primary_key=True)
    alert_uid = db.Column(db.String(80), unique=True, nullable=False, index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    device_id = db.Column(db.Integer, db.ForeignKey("devices.id", ondelete="SET NULL"), nullable=True, index=True)
    alert_type = db.Column(db.String(50), nullable=False)
    # critical_vitals, fall_detected, device_emergency, manual_sos
    severity = db.Column(db.String(10), nullable=False, default="P0")  # P0, P1
    message = db.Column(db.Text, nullable=False)
    reason = db.Column(db.String(250), nullable=False)
    local_alarm_triggered = db.Column(db.Boolean, nullable=False, default=True)
    remote_delivery_status = db.Column(db.String(30), nullable=False, default="pending", index=True)
    # pending, acknowledged, suppressed_flood
    fingerprint = db.Column(db.String(120), nullable=True, index=True)
    suppressed_count = db.Column(db.Integer, nullable=False, default=0)
    is_simulated = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    acknowledged_at = db.Column(db.DateTime, nullable=True)

    device = db.relationship("Device", foreign_keys=[device_id])
    patient = db.relationship("Patient", foreign_keys=[patient_id])

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "alert_uid": self.alert_uid,
            "patient_id": self.patient_id,
            "device_id": self.device_id,
            "device_uid": self.device.device_uid if self.device else None,
            "alert_type": self.alert_type,
            "severity": self.severity,
            "message": self.message,
            "reason": self.reason,
            "local_alarm_triggered": self.local_alarm_triggered,
            "remote_delivery_status": self.remote_delivery_status,
            "suppressed_count": self.suppressed_count,
            "is_simulated": self.is_simulated,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "acknowledged_at": self.acknowledged_at.isoformat() if self.acknowledged_at else None,
        }


class TransmissionQueueItem(db.Model):
    __tablename__ = "transmission_queue"

    id = db.Column(db.Integer, primary_key=True)
    record_uid = db.Column(db.String(80), unique=True, nullable=False, index=True)
    device_id = db.Column(db.Integer, db.ForeignKey("devices.id", ondelete="SET NULL"), nullable=True, index=True)
    device_uid = db.Column(db.String(64), nullable=False, default="EXO-001", index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id", ondelete="SET NULL"), nullable=True, index=True)
    record_type = db.Column(db.String(50), nullable=False, index=True)
    priority = db.Column(db.String(10), nullable=False, default="P2", index=True)  # P0..P4
    priority_rank = db.Column(db.Integer, nullable=False, default=2, index=True)  # 0=P0 .. 4=P4
    payload_json = db.Column(db.Text, nullable=False)
    payload_bytes = db.Column(db.Integer, nullable=False, default=128)
    is_summary = db.Column(db.Boolean, nullable=False, default=False)
    raw_record_uids_json = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(25), nullable=False, default="pending", index=True)
    # pending, transmitting, transmitted, acknowledged, failed
    attempts = db.Column(db.Integer, nullable=False, default=0)
    retry_count = db.Column(db.Integer, nullable=False, default=0)
    chunks_total = db.Column(db.Integer, nullable=False, default=1)
    chunks_sent = db.Column(db.Integer, nullable=False, default=0)
    deadline_at = db.Column(db.DateTime, nullable=True)
    selection_reason = db.Column(db.String(300), nullable=True)
    last_error = db.Column(db.String(250), nullable=True)
    is_synthetic = db.Column(db.Boolean, nullable=False, default=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    last_attempt_at = db.Column(db.DateTime, nullable=True)
    acknowledged_at = db.Column(db.DateTime, nullable=True)

    PRIORITY_MAP = {"P0": 0, "P1": 1, "P2": 2, "P3": 3, "P4": 4}

    def get_payload(self) -> dict:
        try:
            return json.loads(self.payload_json or "{}")
        except ValueError:
            return {}

    def get_raw_uids(self) -> list[str]:
        if not self.raw_record_uids_json:
            return []
        try:
            data = json.loads(self.raw_record_uids_json)
            return data if isinstance(data, list) else []
        except ValueError:
            return []

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "record_uid": self.record_uid,
            "device_id": self.device_id,
            "device_uid": self.device_uid,
            "patient_id": self.patient_id,
            "record_type": self.record_type,
            "priority": self.priority,
            "priority_rank": self.priority_rank,
            "payload_bytes": self.payload_bytes,
            "is_summary": self.is_summary,
            "status": self.status,
            "attempts": self.attempts,
            "retry_count": self.retry_count,
            "chunks_total": self.chunks_total,
            "chunks_sent": self.chunks_sent,
            "selection_reason": self.selection_reason,
            "last_error": self.last_error,
            "is_synthetic": self.is_synthetic,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "last_attempt_at": self.last_attempt_at.isoformat() if self.last_attempt_at else None,
            "acknowledged_at": self.acknowledged_at.isoformat() if self.acknowledged_at else None,
        }


class DeliveryAcknowledgement(db.Model):
    __tablename__ = "delivery_acknowledgements"

    id = db.Column(db.Integer, primary_key=True)
    record_uid = db.Column(db.String(80), unique=True, nullable=False, index=True)
    device_uid = db.Column(db.String(64), nullable=False, index=True)
    record_type = db.Column(db.String(50), nullable=False)
    priority = db.Column(db.String(10), nullable=False)
    received_bytes = db.Column(db.Integer, nullable=False, default=0)
    chunk_count = db.Column(db.Integer, nullable=False, default=1)
    duplicate_attempts_blocked = db.Column(db.Integer, nullable=False, default=0)
    is_synthetic = db.Column(db.Boolean, nullable=False, default=False, index=True)
    server_received_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "record_uid": self.record_uid,
            "device_uid": self.device_uid,
            "record_type": self.record_type,
            "priority": self.priority,
            "received_bytes": self.received_bytes,
            "chunk_count": self.chunk_count,
            "duplicate_attempts_blocked": self.duplicate_attempts_blocked,
            "server_received_at": self.server_received_at.isoformat() if self.server_received_at else None,
        }


class AccessLog(db.Model):
    __tablename__ = "access_logs"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    user_email = db.Column(db.String(150), nullable=True)
    user_role = db.Column(db.String(30), nullable=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id", ondelete="SET NULL"), nullable=True, index=True)
    action = db.Column(db.String(80), nullable=False, index=True)
    resource = db.Column(db.String(120), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="allowed", index=True)  # allowed, denied
    ip_address = db.Column(db.String(64), nullable=True)
    details = db.Column(db.String(300), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "user_email": self.user_email,
            "user_role": self.user_role,
            "patient_id": self.patient_id,
            "action": self.action,
            "resource": self.resource,
            "status": self.status,
            "ip_address": self.ip_address,
            "details": self.details,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class NetworkEvent(db.Model):
    __tablename__ = "network_events"

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.String(64), nullable=False, index=True)
    event_type = db.Column(db.String(40), nullable=False, index=True)
    device_uid = db.Column(db.String(64), nullable=True)
    record_uid = db.Column(db.String(80), nullable=True)
    details = db.Column(db.String(300), nullable=False)
    throughput_kbps = db.Column(db.Float, nullable=True)
    is_synthetic = db.Column(db.Boolean, nullable=False, default=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "event_type": self.event_type,
            "device_uid": self.device_uid,
            "record_uid": self.record_uid,
            "details": self.details,
            "throughput_kbps": self.throughput_kbps,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class SimulationRun(db.Model):
    __tablename__ = "simulation_runs"

    id = db.Column(db.Integer, primary_key=True)
    seed = db.Column(db.Integer, nullable=False)
    scenario_name = db.Column(db.String(100), nullable=False)
    results_json = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    def get_results(self) -> dict:
        try:
            return json.loads(self.results_json or "{}")
        except ValueError:
            return {}

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "seed": self.seed,
            "scenario_name": self.scenario_name,
            "results": self.get_results(),
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class DeviceReassignmentLog(db.Model):
    __tablename__ = "device_reassignment_logs"

    id = db.Column(db.Integer, primary_key=True)
    device_id = db.Column(db.Integer, db.ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True)
    device_code = db.Column(db.String(40), nullable=True, index=True)
    device_uid = db.Column(db.String(64), nullable=False, index=True)
    from_patient_id = db.Column(db.Integer, db.ForeignKey("patients.id", ondelete="SET NULL"), nullable=True)
    to_patient_id = db.Column(db.Integer, db.ForeignKey("patients.id", ondelete="SET NULL"), nullable=True)
    reassigned_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reason = db.Column(db.String(250), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "device_id": self.device_id,
            "device_code": self.device_code,
            "device_uid": self.device_uid,
            "from_patient_id": self.from_patient_id,
            "to_patient_id": self.to_patient_id,
            "reassigned_by_user_id": self.reassigned_by_user_id,
            "reason": self.reason,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class PrivopsTestReport(db.Model):
    __tablename__ = "privops_test_reports"

    id = db.Column(db.Integer, primary_key=True)
    report_uid = db.Column(db.String(60), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    input_type = db.Column(db.String(20), nullable=False)  # text | photo
    detected_fields_json = db.Column(db.Text, nullable=False, default="[]")
    detected_count = db.Column(db.Integer, nullable=False, default=0)
    risk_level = db.Column(db.String(20), nullable=False, default="LOW")
    protection_method = db.Column(db.String(80), nullable=False)
    masked_preview = db.Column(db.Text, nullable=True)
    ciphertext_b64 = db.Column(db.Text, nullable=True)
    original_image_path = db.Column(db.String(260), nullable=True)
    redacted_image_path = db.Column(db.String(260), nullable=True)
    encrypted_file_path = db.Column(db.String(260), nullable=True)
    encryption_status = db.Column(db.String(40), nullable=False, default="None")
    ocr_status = db.Column(db.String(160), nullable=True)
    is_temporary = db.Column(db.Boolean, nullable=False, default=True, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    def get_detected_fields(self) -> list:
        try:
            data = json.loads(self.detected_fields_json or "[]")
            return data if isinstance(data, list) else []
        except ValueError:
            return []

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "report_uid": self.report_uid,
            "input_type": self.input_type,
            "detected_fields": self.get_detected_fields(),
            "detected_count": self.detected_count,
            "risk_level": self.risk_level,
            "protection_method": self.protection_method,
            "masked_preview": self.masked_preview,
            "has_ciphertext": bool(self.ciphertext_b64),
            "encryption_status": self.encryption_status,
            "ocr_status": self.ocr_status,
            "is_temporary": self.is_temporary,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

