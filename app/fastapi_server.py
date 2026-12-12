"""
FastAPI REST API server for CALLETON, WINS, and PRIVOPS.
Shares the exact same SQLAlchemy models and SQLite/PostgreSQL database as the Flask web dashboard.

Run independently with:
    uvicorn app.fastapi_server:fastapi_app --host 127.0.0.1 --port 8000 --reload
"""

import json
import os
from typing import Optional
from fastapi import FastAPI, HTTPException, Header
from pydantic import BaseModel, Field

from app import create_app
from app.extensions import db
from app.models import (
    Patient,
    Device,
    EmergencyAlert,
    TransmissionQueueItem,
    DeliveryAcknowledgement,
    AccessLog,
)
from app.services.privops_service import validate_device_message, log_access
from app.wins.engine import WinsServerReceiver, WinsEngine
from app.wins.simulator import NetworkSimulator
from app.wins.benchmark import run_comparison_benchmark

_flask_app = create_app(os.environ.get("FLASK_ENV", "development"))

fastapi_app = FastAPI(
    title="CALLETON – Intelligent Assistive Mobility & WINS API",
    version="2.0.0",
    description="FastAPI REST interface for CALLETON monitoring, WINS priority delivery, and PRIVOPS security.",
)


class WinsIngestPayload(BaseModel):
    record_uid: str = Field(..., min_length=3, max_length=80)
    device_uid: str = Field(..., min_length=2, max_length=64)
    record_type: str = Field(..., min_length=2, max_length=50)
    priority: str = Field("P2", pattern="^P[0-4]$")
    payload: dict = Field(default_factory=dict)
    sequence_number: Optional[int] = None


class BenchmarkRequest(BaseModel):
    seed: int = 42
    scenario: str = "emergency_preemption"


@fastapi_app.get("/api/v1/health")
def api_v1_health():
    with _flask_app.app_context():
        return {
            "status": "ok",
            "platform": "CALLETON + WINS + PRIVOPS",
            "patients": Patient.query.count(),
            "devices": Device.query.count(),
            "pending_wins_records": TransmissionQueueItem.query.filter(
                TransmissionQueueItem.status != "acknowledged"
            ).count(),
        }


@fastapi_app.post("/api/v1/wins/ingest")
def api_v1_wins_ingest(
    body: WinsIngestPayload,
    x_device_id: Optional[str] = Header(default=None),
    x_device_key: Optional[str] = Header(default=None),
):
    with _flask_app.app_context():
        dev_uid = x_device_id or body.device_uid
        device, err_msg, code = validate_device_message(
            device_uid=dev_uid,
            raw_key=x_device_key,
            sequence_number=body.sequence_number,
        )
        if err_msg:
            raise HTTPException(status_code=code, detail=err_msg)

        encoded_len = len(json.dumps(body.payload).encode("utf-8"))
        ack = WinsServerReceiver.receive_record(
            record_uid=body.record_uid,
            device_uid=device.device_uid,
            record_type=body.record_type,
            priority=body.priority,
            received_bytes=encoded_len,
        )
        item = TransmissionQueueItem.query.filter_by(record_uid=body.record_uid).first()
        if item:
            item.status = "acknowledged"
        db.session.commit()
        log_access(
            action="fastapi_wins_ingest",
            resource=f"device:{device.device_uid}",
            status="allowed",
            patient_id=device.patient_id,
            user_role="device",
            details=f"record_uid={body.record_uid}, dup={ack['duplicate_blocked']}",
        )
        return ack


@fastapi_app.get("/api/v1/wins/status")
def api_v1_wins_status():
    with _flask_app.app_context():
        pending = TransmissionQueueItem.query.filter(TransmissionQueueItem.status != "acknowledged").all()
        acks = DeliveryAcknowledgement.query.order_by(DeliveryAcknowledgement.server_received_at.desc()).limit(25).all()
        return {
            "pending_count": len(pending),
            "acknowledged_count": DeliveryAcknowledgement.query.count(),
            "pending_items": [p.to_dict() for p in pending],
            "recent_acknowledgements": [a.to_dict() for a in acks],
        }


@fastapi_app.post("/api/v1/wins/simulate")
def api_v1_wins_simulate(req: BenchmarkRequest):
    with _flask_app.app_context():
        net = NetworkSimulator(seed=req.seed, scenario=req.scenario, total_duration_s=20.0)
        net.set_manual_connection(True)
        engine = WinsEngine(initial_kbps=22.0)
        return engine.run_transmission_cycle(net, session_id=f"fastapi-{req.seed}", max_chunks=25)


@fastapi_app.post("/api/v1/analytics/compare")
def api_v1_analytics_compare(req: BenchmarkRequest):
    return run_comparison_benchmark(seed=req.seed, scenario=req.scenario)


@fastapi_app.get("/api/v1/devices")
def api_v1_devices():
    with _flask_app.app_context():
        return {"devices": [d.to_dict() for d in Device.query.all()]}


@fastapi_app.get("/api/v1/emergencies")
def api_v1_emergencies():
    with _flask_app.app_context():
        alerts = EmergencyAlert.query.order_by(EmergencyAlert.created_at.desc()).limit(30).all()
        return {"emergencies": [a.to_dict() for a in alerts]}


@fastapi_app.get("/api/v1/privops/logs")
def api_v1_privops_logs():
    with _flask_app.app_context():
        logs = AccessLog.query.order_by(AccessLog.created_at.desc()).limit(50).all()
        return {"access_logs": [l.to_dict() for l in logs]}

