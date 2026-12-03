from app.extensions import db
from app.models import Notification, Patient, HealthRecord, ActivityRecord, Device


def _notify_patient_and_caregivers(
    patient: Patient,
    title: str,
    description: str,
    category: str,
    severity: str = "warning",
) -> list[Notification]:
    """Create a notification for the patient user and any assigned caregivers."""
    recipients = set()
    if patient.user_id:
        recipients.add(patient.user_id)
    for cg in patient.caregivers:
        recipients.add(cg.id)

    created = []
    for uid in recipients:
        notif = Notification(
            user_id=uid,
            patient_id=patient.id,
            title=title,
            description=description,
            category=category,
            severity=severity,
        )
        db.session.add(notif)
        created.append(notif)
    return created


def evaluate_health_record_alerts(patient: Patient, record: HealthRecord) -> list[Notification]:
    """Check a newly saved HealthRecord against patient's configured thresholds."""
    t = patient.get_thresholds()
    alerts: list[Notification] = []
    p_type = record.parameter_type
    val = record.value_primary
    val2 = record.value_secondary
    sim_tag = " [Simulated Reading]" if record.is_simulated else ""
    disclaimer = " Informational alert only — not a medical diagnosis. Consult a healthcare professional if needed."

    if p_type == "heart_rate" and val is not None:
        if val > t["heart_rate_max"]:
            alerts.extend(
                _notify_patient_and_caregivers(
                    patient,
                    f"Elevated Heart Rate ({val:.0f} BPM){sim_tag}",
                    f"Recorded heart rate of {val:.0f} BPM exceeds configured upper threshold ({t['heart_rate_max']} BPM).{disclaimer}",
                    "health",
                    "warning",
                )
            )
        elif val < t["heart_rate_min"]:
            alerts.extend(
                _notify_patient_and_caregivers(
                    patient,
                    f"Low Heart Rate ({val:.0f} BPM){sim_tag}",
                    f"Recorded heart rate of {val:.0f} BPM is below configured threshold ({t['heart_rate_min']} BPM).{disclaimer}",
                    "health",
                    "warning",
                )
            )

    elif p_type == "blood_pressure" and val is not None and val2 is not None:
        if val >= t["systolic_max"] or val2 >= t["diastolic_max"]:
            alerts.extend(
                _notify_patient_and_caregivers(
                    patient,
                    f"High Blood Pressure ({val:.0f}/{val2:.0f} mmHg){sim_tag}",
                    f"Reading {val:.0f}/{val2:.0f} mmHg exceeds configured threshold ({t['systolic_max']}/{t['diastolic_max']} mmHg).{disclaimer}",
                    "health",
                    "warning",
                )
            )
        elif val < t["systolic_min"] or val2 < t["diastolic_min"]:
            alerts.extend(
                _notify_patient_and_caregivers(
                    patient,
                    f"Low Blood Pressure ({val:.0f}/{val2:.0f} mmHg){sim_tag}",
                    f"Reading {val:.0f}/{val2:.0f} mmHg is below configured threshold ({t['systolic_min']}/{t['diastolic_min']} mmHg).{disclaimer}",
                    "health",
                    "warning",
                )
            )

    elif p_type == "spo2" and val is not None:
        if val < t["spo2_min"]:
            alerts.extend(
                _notify_patient_and_caregivers(
                    patient,
                    f"Low SpO2 Reading ({val:.1f}%){sim_tag}",
                    f"Oxygen saturation of {val:.1f}% is below configured limit ({t['spo2_min']}%).{disclaimer}",
                    "health",
                    "critical" if val < 88 else "warning",
                )
            )

    elif p_type == "temperature" and val is not None:
        temp_c = (val - 32.0) * 5.0 / 9.0 if (record.unit or "C").upper().startswith("F") else val
        if temp_c > t["temp_c_max"] or temp_c < t["temp_c_min"]:
            alerts.extend(
                _notify_patient_and_caregivers(
                    patient,
                    f"Body Temperature Outside Threshold ({temp_c:.1f} C){sim_tag}",
                    f"Recorded temperature {temp_c:.1f} C is outside configured range ({t['temp_c_min']}–{t['temp_c_max']} C).{disclaimer}",
                    "health",
                    "warning",
                )
            )

    elif p_type == "blood_glucose_fasting" and val is not None:
        if val > t["glucose_fasting_max"] or val < t["glucose_fasting_min"]:
            alerts.extend(
                _notify_patient_and_caregivers(
                    patient,
                    f"Fasting Blood Glucose Alert ({val:.0f} mg/dL){sim_tag}",
                    f"Fasting glucose {val:.0f} mg/dL is outside configured range ({t['glucose_fasting_min']}–{t['glucose_fasting_max']} mg/dL).{disclaimer}",
                    "health",
                    "warning",
                )
            )

    elif p_type == "blood_glucose_post_meal" and val is not None:
        if val > t["glucose_post_meal_max"]:
            alerts.extend(
                _notify_patient_and_caregivers(
                    patient,
                    f"Post-Meal Blood Glucose Alert ({val:.0f} mg/dL){sim_tag}",
                    f"Post-meal glucose {val:.0f} mg/dL exceeds configured limit ({t['glucose_post_meal_max']} mg/dL).{disclaimer}",
                    "health",
                    "warning",
                )
            )

    elif p_type == "irregular_heartbeat":
        symptoms_text = record.symptoms or "Reported symptoms"
        alerts.extend(
            _notify_patient_and_caregivers(
                patient,
                "Irregular Heartbeat Symptom Log Submitted",
                f"Patient logged symptoms ({symptoms_text}). This log is for clinical review only and is not a diagnosis of arrhythmia.{disclaimer}",
                "health",
                "warning",
            )
        )

    return alerts


def evaluate_activity_alerts(patient: Patient, record: ActivityRecord) -> list[Notification]:
    """Generate informational alerts for possible falls or prolonged inactivity."""
    alerts: list[Notification] = []
    t = patient.get_thresholds()
    sim_tag = " [Simulated]" if record.is_simulated else ""

    if record.activity_type == "possible_fall":
        alerts.extend(
            _notify_patient_and_caregivers(
                patient,
                f"Possible Fall Event Logged{sim_tag}",
                "A possible fall event was recorded. Please verify user safety directly. This platform is not an emergency response service.",
                "activity",
                "critical",
            )
        )
    elif record.activity_type in ("sitting", "resting") and record.duration_minutes >= t["sedentary_minutes_max"]:
        alerts.extend(
            _notify_patient_and_caregivers(
                patient,
                f"Prolonged Inactivity Notice ({record.duration_minutes} min){sim_tag}",
                f"Activity log shows {record.duration_minutes} minutes of sedentary time (threshold: {t['sedentary_minutes_max']} min). Consider supervised light movement if appropriate.",
                "activity",
                "info",
            )
        )
    return alerts


def evaluate_device_alerts(device: Device) -> list[Notification]:
    """Check exoskeleton device battery or connection faults."""
    if not device.patient:
        return []
    patient = device.patient
    t = patient.get_thresholds()
    alerts: list[Notification] = []
    sim_tag = " [Simulated]" if device.is_simulated_mode else ""

    if device.battery_percentage is not None and device.battery_percentage <= t["battery_low_pct"]:
        existing = Notification.query.filter_by(
            patient_id=patient.id,
            category="device",
            is_read=False,
        ).filter(Notification.title.like("Low Exoskeleton Battery%")).first()
        if not existing:
            alerts.extend(
                _notify_patient_and_caregivers(
                    patient,
                    f"Low Exoskeleton Battery ({device.battery_percentage:.0f}%){sim_tag}",
                    f"Device {device.device_uid} battery is at {device.battery_percentage:.0f}%. Recharge before supervised operation.",
                    "device",
                    "warning",
                )
            )

    if device.connection_status == "offline":
        existing = Notification.query.filter_by(
            patient_id=patient.id,
            category="device",
            is_read=False,
        ).filter(Notification.title.like("Exoskeleton Disconnected%")).first()
        if not existing:
            alerts.extend(
                _notify_patient_and_caregivers(
                    patient,
                    f"Exoskeleton Disconnected ({device.device_uid})",
                    f"Device {device.device_uid} is currently offline or awaiting telemetry synchronization.",
                    "device",
                    "warning",
                )
            )
    return alerts
