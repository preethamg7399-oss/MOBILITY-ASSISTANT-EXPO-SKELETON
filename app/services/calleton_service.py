import uuid
from app.extensions import db
from app.models import (
    Patient,
    Device,
    HealthRecord,
    Notification,
    DeviceEvent,
    EmergencyAlert,
)
from app.wins.storage import enqueue_record


SENSOR_BOUNDS = {
    "heart_rate": (25.0, 240.0, "BPM"),
    "spo2": (50.0, 100.0, "%"),
    "temperature": (30.0, 43.0, "C"),
}


def trigger_local_emergency(
    patient: Patient,
    alert_type: str,
    message: str,
    reason: str,
    device: Device | None = None,
    severity: str = "P0",
    is_simulated: bool = True,
) -> EmergencyAlert:
    """
    B6 & B7: Trigger local safety emergency immediately (works offline without internet)
    AND queue remote emergency notification in WINS with P0 priority.
    """
    alert_uid = f"EMG-{uuid.uuid4().hex[:10].upper()}"
    alert = EmergencyAlert(
        alert_uid=alert_uid,
        patient_id=patient.id,
        device_id=device.id if device else None,
        alert_type=alert_type,
        severity=severity,
        message=message,
        reason=reason,
        local_alarm_triggered=True,
        remote_delivery_status="pending",
        fingerprint=f"{patient.id}:{alert_type}:{severity}",
        is_simulated=is_simulated,
    )
    db.session.add(alert)

    # Local notification stored immediately (independent of remote network)
    recipients = {patient.user_id} | {cg.id for cg in patient.caregivers}
    for uid in recipients:
        if uid:
            db.session.add(
                Notification(
                    user_id=uid,
                    patient_id=patient.id,
                    title=f"[LOCAL ALARM] {alert_type.replace('_', ' ').title()}",
                    description=f"{message} (Reason: {reason}). Local warning active; remote WINS delivery pending.",
                    category="health" if alert_type != "device_emergency" else "device",
                    severity="critical",
                )
            )
    db.session.commit()

    enqueue_record(
        device_uid=device.device_uid if device else f"PAT-{patient.id}",
        device_id=device.id if device else None,
        patient_id=patient.id,
        record_type="emergency_alert",
        priority=severity,
        payload={
            "alert_uid": alert_uid,
            "patient_id": patient.id,
            "alert_type": alert_type,
            "message": message,
            "reason": reason,
            "is_simulated": is_simulated,
        },
        record_uid=alert_uid,
        deadline_seconds=10,
        fingerprint=alert.fingerprint if severity != "P0" else None,
        is_synthetic=is_simulated,
    )
    return alert


def validate_and_process_vital(
    patient: Patient,
    parameter_type: str,
    value: float | None,
    source: str = "sensor_simulated",
    device: Device | None = None,
    is_simulated: bool = True,
    notes: str = "",
) -> dict:
    """
    B1, B2, B3:
    - Detects disconnected/missing sensors or invalid values.
    - Applies false-alert prevention (2 repeated readings for non-critical P1 warnings).
    - Fires immediate P0 emergency for severe critical readings.
    - Enqueues valid readings in WINS (P2 for latest health readings).
    """
    dev_uid = device.device_uid if device else f"PAT-{patient.id}"

    # B2: Sensor disconnection check
    if value is None:
        evt = DeviceEvent(
            device_id=device.id if device else 1,
            patient_id=patient.id,
            event_type="sensor_disconnect",
            severity="warning",
            description=f"Sensor for {parameter_type} reported missing/disconnected reading.",
            is_simulated=is_simulated,
        )
        if device:
            db.session.add(evt)
            device.fault_status = f"Sensor Disconnected ({parameter_type})"
            db.session.commit()
        enqueue_record(
            device_uid=dev_uid,
            device_id=device.id if device else None,
            patient_id=patient.id,
            record_type="device_event",
            priority="P1",
            payload={"event": "sensor_disconnect", "parameter": parameter_type},
            fingerprint=f"{dev_uid}:disconnect:{parameter_type}",
            is_synthetic=is_simulated,
        )
        return {"valid": False, "status": "sensor_disconnected", "reason": f"{parameter_type} sensor disconnected"}

    # B2: Bounds validation
    if parameter_type in SENSOR_BOUNDS:
        lo, hi, unit = SENSOR_BOUNDS[parameter_type]
        if value < lo or value > hi:
            if device:
                db.session.add(
                    DeviceEvent(
                        device_id=device.id,
                        patient_id=patient.id,
                        event_type="invalid_reading",
                        severity="warning",
                        description=f"Invalid {parameter_type} value {value} {unit} (valid: {lo}-{hi}). Marked unreliable.",
                        is_simulated=is_simulated,
                    )
                )
                db.session.commit()
            return {
                "valid": False,
                "status": "invalid_reading",
                "reason": f"{parameter_type} value {value} outside plausible range ({lo}-{hi} {unit})",
            }
    else:
        unit = ""

    # Persist reading
    rec = HealthRecord(
        patient_id=patient.id,
        recorded_by_user_id=patient.user_id,
        parameter_type=parameter_type,
        value_primary=float(value),
        unit=unit,
        source=source,
        notes=notes or None,
        is_simulated=is_simulated,
    )
    db.session.add(rec)
    db.session.commit()

    # Check P0 critical emergency (no false-alert delay!)
    t = patient.get_thresholds()
    critical_reason = None
    warning_reason = None

    if parameter_type == "heart_rate":
        if value >= 150 or value <= 38:
            critical_reason = f"Severe heart rate {value:.0f} BPM (critical bounds <=38 or >=150)"
        elif value > t["heart_rate_max"] or value < t["heart_rate_min"]:
            warning_reason = f"Heart rate {value:.0f} BPM outside threshold ({t['heart_rate_min']}-{t['heart_rate_max']})"
    elif parameter_type == "spo2":
        if value < 88:
            critical_reason = f"Severe hypoxemia risk: SpO2 {value:.1f}% (< 88%)"
        elif value < t["spo2_min"]:
            warning_reason = f"Low SpO2 {value:.1f}% (< {t['spo2_min']}%)"
    elif parameter_type == "temperature":
        if value >= 39.5 or value <= 34.0:
            critical_reason = f"Critical body temperature {value:.1f} C"
        elif value > t["temp_c_max"] or value < t["temp_c_min"]:
            warning_reason = f"Temperature {value:.1f} C outside threshold ({t['temp_c_min']}-{t['temp_c_max']})"

    alert_triggered = None
    if critical_reason:
        alert_triggered = trigger_local_emergency(
            patient=patient,
            alert_type="critical_vitals",
            message=f"Critical {parameter_type.replace('_', ' ')} reading: {value} {unit}",
            reason=critical_reason,
            device=device,
            severity="P0",
            is_simulated=is_simulated,
        )
    elif warning_reason:
        # B3 False Alert Prevention: require 2 consecutive abnormal readings for non-critical P1 warnings
        prev_two = (
            HealthRecord.query.filter_by(patient_id=patient.id, parameter_type=parameter_type)
            .order_by(HealthRecord.recorded_at.desc())
            .limit(2)
            .all()
        )
        confirmed = len(prev_two) >= 2 and _is_abnormal(parameter_type, prev_two[1].value_primary, t)
        if confirmed:
            alert_triggered = trigger_local_emergency(
                patient=patient,
                alert_type="vitals_warning",
                message=f"Confirmed repeated {parameter_type.replace('_', ' ')} warning: {value} {unit}",
                reason=f"{warning_reason} (confirmed across 2 consecutive readings)",
                device=device,
                severity="P1",
                is_simulated=is_simulated,
            )

    # Queue routine P2 reading in WINS
    enqueue_record(
        device_uid=dev_uid,
        device_id=device.id if device else None,
        patient_id=patient.id,
        record_type="health_reading",
        priority="P2",
        payload={
            "health_record_id": rec.id,
            "parameter_type": parameter_type,
            "value": value,
            "unit": unit,
            "is_simulated": is_simulated,
        },
        deadline_seconds=120,
        is_synthetic=is_simulated,
    )

    return {
        "valid": True,
        "status": "critical_alert" if critical_reason else ("warning_confirmed" if alert_triggered else "normal"),
        "record": rec.to_dict(),
        "alert": alert_triggered.to_dict() if alert_triggered else None,
    }


def _is_abnormal(param: str, val: float | None, t: dict) -> bool:
    if val is None:
        return False
    if param == "heart_rate":
        return val > t["heart_rate_max"] or val < t["heart_rate_min"]
    if param == "spo2":
        return val < t["spo2_min"]
    if param == "temperature":
        return val > t["temp_c_max"] or val < t["temp_c_min"]
    return False


def evaluate_device_health_and_faults(
    device: Device,
    battery_pct: float | None = None,
    temperature_c: float | None = None,
    vibration_level: float | None = None,
    motor_status: str | None = None,
    charging_status: str | None = None,
    is_simulated: bool = True,
) -> list[DeviceEvent]:
    """B4 & B5: Detect abnormal motor behavior, excessive temperature, excessive vibration, and low battery."""
    events: list[DeviceEvent] = []
    if battery_pct is not None:
        device.battery_percentage = float(battery_pct)
    if temperature_c is not None:
        device.temperature_c = float(temperature_c)
    if vibration_level is not None:
        device.vibration_level = float(vibration_level)
    if motor_status:
        device.motor_status = motor_status
    if charging_status:
        device.charging_status = charging_status

    if device.battery_percentage is not None and device.battery_percentage <= 20.0:
        evt = DeviceEvent(
            device_id=device.id,
            patient_id=device.patient_id,
            event_type="low_battery",
            severity="critical" if device.battery_percentage <= 10.0 else "warning",
            description=f"Battery low at {device.battery_percentage:.1f}% ({device.charging_status}).",
            is_simulated=is_simulated,
        )
        db.session.add(evt)
        events.append(evt)
        enqueue_record(
            device_uid=device.device_uid,
            device_id=device.id,
            patient_id=device.patient_id,
            record_type="device_event",
            priority="P1",
            payload={"event_type": "low_battery", "battery_percentage": device.battery_percentage},
            fingerprint=f"{device.device_uid}:low_battery",
            is_synthetic=is_simulated,
        )

    if device.temperature_c is not None and device.temperature_c >= 48.0:
        evt = DeviceEvent(
            device_id=device.id,
            patient_id=device.patient_id,
            event_type="over_temperature",
            severity="critical",
            description=f"Actuator/controller temperature high: {device.temperature_c:.1f} C.",
            is_simulated=is_simulated,
        )
        db.session.add(evt)
        events.append(evt)
        device.fault_status = f"Over-Temperature ({device.temperature_c:.1f} C)"
        if device.patient:
            trigger_local_emergency(
                patient=device.patient,
                alert_type="device_emergency",
                message=f"Exoskeleton {device.device_uid} over-temperature ({device.temperature_c:.1f} C)",
                reason="Hardware thermal limit exceeded (>= 48 C)",
                device=device,
                severity="P0",
                is_simulated=is_simulated,
            )

    if device.vibration_level is not None and device.vibration_level >= 2.5:
        evt = DeviceEvent(
            device_id=device.id,
            patient_id=device.patient_id,
            event_type="excessive_vibration",
            severity="warning",
            description=f"Excessive vibration detected ({device.vibration_level:.2f} g).",
            is_simulated=is_simulated,
        )
        db.session.add(evt)
        events.append(evt)
        device.fault_status = f"Excessive Vibration ({device.vibration_level:.2f} g)"

    if motor_status and "fault" in motor_status.lower():
        evt = DeviceEvent(
            device_id=device.id,
            patient_id=device.patient_id,
            event_type="motor_fault",
            severity="critical",
            description=f"Abnormal motor behavior reported: {motor_status}",
            is_simulated=is_simulated,
        )
        db.session.add(evt)
        events.append(evt)
        device.fault_status = motor_status
        if device.patient:
            trigger_local_emergency(
                patient=device.patient,
                alert_type="device_emergency",
                message=f"Exoskeleton {device.device_uid} motor fault: {motor_status}",
                reason="Motor fault reported by hardware telemetry",
                device=device,
                severity="P0",
                is_simulated=is_simulated,
            )

    db.session.commit()
    return events

