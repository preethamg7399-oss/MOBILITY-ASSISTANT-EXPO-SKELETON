import math
from typing import Callable
from app.extensions import db
from app.models.calleton import (
    TransmissionQueueItem,
    DeliveryAcknowledgement,
    EmergencyAlert,
    NetworkEvent,
)
from app.models.user import utcnow
from app.wins.scheduler import WinsScheduler
from app.wins.simulator import NetworkSimulator


class WinsServerReceiver:
    """
    Idempotent server delivery receiver & acknowledgement store.
    Guarantees duplicate deliveries never create duplicate DB entries.
    """

    @staticmethod
    def receive_record(
        record_uid: str,
        device_uid: str,
        record_type: str,
        priority: str,
        received_bytes: int,
        chunk_count: int = 1,
        is_synthetic: bool = False,
    ) -> dict:
        existing = DeliveryAcknowledgement.query.filter_by(record_uid=record_uid).first()
        if existing:
            existing.duplicate_attempts_blocked += 1
            db.session.commit()
            return {
                "ack": True,
                "duplicate_blocked": True,
                "record_uid": record_uid,
                "server_received_at": existing.server_received_at.isoformat(),
            }

        now = utcnow()
        ack_row = DeliveryAcknowledgement(
            record_uid=record_uid,
            device_uid=device_uid,
            record_type=record_type,
            priority=priority,
            received_bytes=received_bytes,
            chunk_count=chunk_count,
            duplicate_attempts_blocked=0,
            is_synthetic=bool(is_synthetic),
            server_received_at=now,
        )
        db.session.add(ack_row)

        # Mark corresponding EmergencyAlert acknowledged if applicable
        if record_type == "emergency_alert":
            alert = EmergencyAlert.query.filter_by(alert_uid=record_uid).first()
            if alert:
                alert.remote_delivery_status = "acknowledged"
                alert.acknowledged_at = now

        db.session.commit()
        return {
            "ack": True,
            "duplicate_blocked": False,
            "record_uid": record_uid,
            "server_received_at": now.isoformat(),
        }


class WinsEngine:
    """
    Adaptive chunk transmission engine with:
    - Throughput estimation from observed chunk transfers (no future window knowledge)
    - Chunk-boundary P0 emergency preemption
    - At-least-once delivery with idempotent ACK recovery
    """

    def __init__(self, initial_kbps: float = 24.0):
        self.observed_kbps = float(initial_kbps)

    def current_chunk_size_bytes(self) -> int:
        # Target ~0.20s per chunk based strictly on past observed throughput
        bytes_per_sec = (self.observed_kbps * 1000.0) / 8.0
        return max(64, min(512, int(bytes_per_sec * 0.20)))

    def _update_throughput_ema(self, sample_kbps: float) -> None:
        if sample_kbps > 0:
            self.observed_kbps = round(0.60 * self.observed_kbps + 0.40 * sample_kbps, 2)

    def run_transmission_cycle(
        self,
        network: NetworkSimulator,
        session_id: str = "live",
        max_chunks: int = 80,
        mid_cycle_callback: Callable[[int], None] | None = None,
    ) -> dict:
        """
        Execute adaptive transmission while `network.is_connected()` is True.
        Supports mid-cycle callback (e.g., to inject an arriving P0 emergency during routine transfer).
        """
        stats = {
            "session_id": session_id,
            "chunks_sent": 0,
            "acknowledged": [],
            "preemptions": 0,
            "failed_or_lost_acks": 0,
            "duplicates_blocked": 0,
            "stopped_reason": "completed",
            "observed_kbps": self.observed_kbps,
        }

        if not network.is_connected():
            stats["stopped_reason"] = "network_offline"
            db.session.add(
                NetworkEvent(
                    session_id=session_id,
                    event_type="window_closed",
                    details="Network is currently offline; records remain safely queued in SQLite.",
                )
            )
            db.session.commit()
            return stats

        db.session.add(
            NetworkEvent(
                session_id=session_id,
                event_type="window_open",
                details=f"Connection detected (est. {self.observed_kbps:.1f} kbps). Starting adaptive scheduling.",
                throughput_kbps=self.observed_kbps,
            )
        )
        db.session.commit()

        chunk_counter = 0
        while chunk_counter < max_chunks:
            if not network.is_connected():
                stats["stopped_reason"] = "network_disconnected"
                break

            pending = TransmissionQueueItem.query.filter(
                TransmissionQueueItem.status.in_(["pending", "transmitted", "failed", "transmitting"])
            ).all()
            if not pending:
                stats["stopped_reason"] = "queue_empty"
                break

            item, score, reason = WinsScheduler.select_next(pending)
            if item is None:
                break

            chunk_size = self.current_chunk_size_bytes()
            item.chunks_total = max(1, math.ceil(item.payload_bytes / chunk_size))
            if item.chunks_sent >= item.chunks_total:
                item.chunks_sent = 0
            item.selection_reason = reason
            item.status = "transmitting"
            item.attempts += 1
            item.last_attempt_at = utcnow()
            db.session.commit()

            preempted = False
            while item.chunks_sent < item.chunks_total and chunk_counter < max_chunks:
                if mid_cycle_callback:
                    mid_cycle_callback(chunk_counter)

                # A4: Check for arriving P0 emergency at every chunk boundary
                if item.priority_rank > 0:
                    p0_waiting = TransmissionQueueItem.query.filter(
                        TransmissionQueueItem.priority_rank == 0,
                        TransmissionQueueItem.status.in_(["pending", "transmitted", "failed"]),
                    ).first()
                    if p0_waiting:
                        item.status = "pending"
                        item.retry_count += 1
                        item.last_error = f"Preempted at chunk {item.chunks_sent}/{item.chunks_total} by {p0_waiting.record_uid}"
                        stats["preemptions"] += 1
                        db.session.add(
                            NetworkEvent(
                                session_id=session_id,
                                event_type="preemption",
                                device_uid=p0_waiting.device_uid,
                                record_uid=p0_waiting.record_uid,
                                details=f"Emergency {p0_waiting.record_uid} (P0) preempted {item.record_uid} ({item.priority}) at chunk boundary {item.chunks_sent}/{item.chunks_total}.",
                            )
                        )
                        db.session.commit()
                        preempted = True
                        break

                res = network.transmit_chunk(min(chunk_size, item.payload_bytes))
                chunk_counter += 1
                stats["chunks_sent"] += 1

                if res.get("observed_kbps"):
                    self._update_throughput_ema(res["observed_kbps"])

                if not res["ok"]:
                    item.status = "pending"
                    item.retry_count += 1
                    item.last_error = res["error"]
                    stats["failed_or_lost_acks"] += 1
                    db.session.add(
                        NetworkEvent(
                            session_id=session_id,
                            event_type="disconnect_or_loss",
                            device_uid=item.device_uid,
                            record_uid=item.record_uid,
                            details=f"Transmission interrupted ({res['error']}) on {item.record_uid} at chunk {item.chunks_sent}/{item.chunks_total}. Preserved for retry.",
                            throughput_kbps=self.observed_kbps,
                        )
                    )
                    db.session.commit()
                    break

                item.chunks_sent += 1
                db.session.commit()

                # Final chunk transmitted: check server acknowledgement
                if item.chunks_sent >= item.chunks_total:
                    if not res["ack_received"]:
                        item.status = "transmitted"
                        item.retry_count += 1
                        item.last_error = "ack_lost"
                        stats["failed_or_lost_acks"] += 1
                        db.session.add(
                            NetworkEvent(
                                session_id=session_id,
                                event_type="ack_lost",
                                device_uid=item.device_uid,
                                record_uid=item.record_uid,
                                details=f"Server ACK lost for {item.record_uid}; kept unacknowledged for idempotent retry.",
                                throughput_kbps=self.observed_kbps,
                            )
                        )
                        db.session.commit()
                    else:
                        ack_res = WinsServerReceiver.receive_record(
                            record_uid=item.record_uid,
                            device_uid=item.device_uid,
                            record_type=item.record_type,
                            priority=item.priority,
                            received_bytes=item.payload_bytes,
                            chunk_count=item.chunks_total,
                            is_synthetic=item.is_synthetic,
                        )
                        if ack_res["duplicate_blocked"]:
                            stats["duplicates_blocked"] += 1
                        item.status = "acknowledged"
                        item.acknowledged_at = utcnow()
                        item.last_error = None
                        stats["acknowledged"].append(item.record_uid)
                        db.session.add(
                            NetworkEvent(
                                session_id=session_id,
                                event_type="chunk_sent",
                                device_uid=item.device_uid,
                                record_uid=item.record_uid,
                                details=f"Acknowledged {item.record_uid} ({item.priority}, {item.payload_bytes}B). {reason}",
                                throughput_kbps=self.observed_kbps,
                            )
                        )
                        db.session.commit()

            if preempted:
                continue

        stats["observed_kbps"] = self.observed_kbps
        return stats

