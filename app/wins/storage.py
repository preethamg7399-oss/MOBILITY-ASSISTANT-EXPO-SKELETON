import json
import math
import uuid
from datetime import timedelta
from app.extensions import db
from app.models.calleton import (
    TransmissionQueueItem,
    EmergencyAlert,
    NetworkEvent,
)
from app.models.user import utcnow


DEFAULT_MAX_QUEUE_CAPACITY = 200
FLOOD_COOLDOWN_SECONDS = 60


def enqueue_record(
    device_uid: str,
    record_type: str,
    priority: str,
    payload: dict,
    patient_id: int | None = None,
    device_id: int | None = None,
    record_uid: str | None = None,
    deadline_seconds: int | None = None,
    chunk_size_bytes: int = 128,
    max_capacity: int = DEFAULT_MAX_QUEUE_CAPACITY,
    fingerprint: str | None = None,
    is_synthetic: bool = False,
) -> tuple[TransmissionQueueItem | None, bool]:
    """
    Persist a record locally in SQLite `transmission_queue` for offline-first delivery.
    Returns (item, suppressed_by_flood_control).
    """
    now = utcnow()
    p_str = priority if priority in TransmissionQueueItem.PRIORITY_MAP else "P2"
    p_rank = TransmissionQueueItem.PRIORITY_MAP[p_str]

    # A9: Emergency Flood Control for repeated identical non-P0 (or rapid duplicate) alerts
    if fingerprint and p_str != "P0":
        cutoff = now - timedelta(seconds=FLOOD_COOLDOWN_SECONDS)
        existing_alert = (
            EmergencyAlert.query.filter(
                EmergencyAlert.fingerprint == fingerprint,
                EmergencyAlert.created_at >= cutoff,
            )
            .order_by(EmergencyAlert.created_at.desc())
            .first()
        )
        if existing_alert:
            existing_alert.suppressed_count += 1
            db.session.commit()
            return None, True

    uid = record_uid or f"REC-{uuid.uuid4().hex[:12].upper()}"
    existing = TransmissionQueueItem.query.filter_by(record_uid=uid).first()
    if existing:
        return existing, False

    # A1: Storage capacity protection — never evict P0 or P1 critical records
    total_count = TransmissionQueueItem.query.count()
    if total_count >= max_capacity:
        _evict_non_critical_records(target_free=max(1, total_count - max_capacity + 1))

    encoded = json.dumps(payload, default=str)
    payload_bytes = max(32, len(encoded.encode("utf-8")))
    chunks_total = max(1, math.ceil(payload_bytes / max(32, chunk_size_bytes)))
    deadline_at = now + timedelta(seconds=deadline_seconds) if deadline_seconds else None

    item = TransmissionQueueItem(
        record_uid=uid,
        device_id=device_id,
        device_uid=device_uid,
        patient_id=patient_id,
        record_type=record_type,
        priority=p_str,
        priority_rank=p_rank,
        payload_json=encoded,
        payload_bytes=payload_bytes,
        is_summary=bool(payload.get("is_summary", False)),
        raw_record_uids_json=json.dumps(payload.get("raw_record_uids", [])) if payload.get("raw_record_uids") else None,
        status="pending",
        chunks_total=chunks_total,
        chunks_sent=0,
        deadline_at=deadline_at,
        is_synthetic=bool(is_synthetic),
        created_at=now,
    )
    db.session.add(item)
    db.session.commit()
    return item, False


def _evict_non_critical_records(target_free: int = 1) -> int:
    """Evict acknowledged first, then oldest P4/P3 routine items. Never deletes P0/P1."""
    removed = 0
    ack_items = (
        TransmissionQueueItem.query.filter_by(status="acknowledged")
        .order_by(TransmissionQueueItem.acknowledged_at.asc())
        .limit(target_free)
        .all()
    )
    for it in ack_items:
        db.session.delete(it)
        removed += 1

    if removed < target_free:
        routine_items = (
            TransmissionQueueItem.query.filter(
                TransmissionQueueItem.priority_rank >= 3,
                TransmissionQueueItem.status != "acknowledged",
            )
            .order_by(TransmissionQueueItem.priority_rank.desc(), TransmissionQueueItem.created_at.asc())
            .limit(target_free - removed)
            .all()
        )
        for it in routine_items:
            db.session.delete(it)
            removed += 1

    if removed > 0:
        db.session.add(
            NetworkEvent(
                session_id="storage",
                event_type="storage_eviction",
                details=f"Evicted {removed} acknowledged/low-priority routine record(s); P0/P1 critical records preserved.",
            )
        )
    return removed


def package_routine_records(device_uid: str, min_batch: int = 4) -> TransmissionQueueItem | None:
    """
    A7: Smart Data Packaging — compact pending P2/P3/P4 raw readings into a summary packet
    while preserving original raw records and independent acknowledgement states.
    """
    raw_items = (
        TransmissionQueueItem.query.filter(
            TransmissionQueueItem.device_uid == device_uid,
            TransmissionQueueItem.is_summary.is_(False),
            TransmissionQueueItem.priority_rank >= 2,
            TransmissionQueueItem.status == "pending",
        )
        .order_by(TransmissionQueueItem.created_at.asc())
        .limit(10)
        .all()
    )
    if len(raw_items) < min_batch:
        return None

    raw_uids = [r.record_uid for r in raw_items]
    summary_uid = f"SUM-{uuid.uuid4().hex[:10].upper()}"
    summary_payload = {
        "is_summary": True,
        "device_uid": device_uid,
        "count": len(raw_items),
        "raw_record_uids": raw_uids,
        "samples": [r.get_payload() for r in raw_items],
    }
    item, _ = enqueue_record(
        device_uid=device_uid,
        patient_id=raw_items[0].patient_id,
        device_id=raw_items[0].device_id,
        record_type="routine_summary",
        priority="P3",
        payload=summary_payload,
        record_uid=summary_uid,
    )
    return item

