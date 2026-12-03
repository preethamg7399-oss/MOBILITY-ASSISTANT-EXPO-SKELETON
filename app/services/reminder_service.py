from datetime import datetime, date, time, timedelta
from app.extensions import db
from app.models import Medicine, MedicineSchedule, Appointment, Notification, Patient, utcnow


def _parse_times(time_str: str) -> list[time]:
    parsed: list[time] = []
    for part in (time_str or "08:00").split(","):
        cleaned = part.strip()
        try:
            hh, mm = cleaned.split(":")
            parsed.append(time(int(hh), int(mm)))
        except (ValueError, TypeError):
            continue
    return parsed or [time(8, 0)]


def ensure_schedules_for_medicine(medicine: Medicine, target_date: date | None = None) -> list[MedicineSchedule]:
    """Ensure MedicineSchedule entries exist for the given medicine on target_date (defaults to today)."""
    day = target_date or utcnow().date()
    if not medicine.is_active:
        return []
    if medicine.start_date and day < medicine.start_date:
        return []
    if medicine.end_date and day > medicine.end_date:
        return []

    created: list[MedicineSchedule] = []
    for t in _parse_times(medicine.scheduled_time):
        sched_dt = datetime.combine(day, t)
        exists = MedicineSchedule.query.filter_by(
            medicine_id=medicine.id,
            scheduled_datetime=sched_dt,
        ).first()
        if not exists:
            item = MedicineSchedule(
                medicine_id=medicine.id,
                patient_id=medicine.patient_id,
                scheduled_datetime=sched_dt,
                status="upcoming",
            )
            db.session.add(item)
            created.append(item)
    return created


def sync_patient_reminders(patient: Patient, now: datetime | None = None) -> dict:
    """
    Sync today's medicine schedules, update due/missed statuses,
    and generate due/missed notifications and upcoming appointment reminders.
    """
    current_dt = now or utcnow()
    today = current_dt.date()

    active_meds = Medicine.query.filter_by(patient_id=patient.id, is_active=True).all()
    for med in active_meds:
        ensure_schedules_for_medicine(med, today)
    db.session.flush()

    day_start = datetime.combine(today, time.min)
    day_end = datetime.combine(today, time.max)
    schedules = (
        MedicineSchedule.query.filter(
            MedicineSchedule.patient_id == patient.id,
            MedicineSchedule.scheduled_datetime >= day_start,
            MedicineSchedule.scheduled_datetime <= day_end,
        )
        .order_by(MedicineSchedule.scheduled_datetime.asc())
        .all()
    )

    due_reminders = []
    for sched in schedules:
        if sched.status in ("taken", "missed"):
            continue
        diff_minutes = (current_dt - sched.scheduled_datetime).total_seconds() / 60.0
        med_name = sched.medicine.name if sched.medicine else "Medicine"
        dosage = sched.medicine.dosage if sched.medicine else ""

        if diff_minutes > 120:
            sched.status = "missed"
            _create_unique_reminder_notification(
                patient,
                f"Missed Medicine: {med_name}",
                f"{med_name} ({dosage}) scheduled for {sched.scheduled_datetime.strftime('%H:%M')} was marked missed. Follow physician guidance.",
                "medicine",
                "warning",
            )
        elif -15 <= diff_minutes <= 120:
            if sched.status == "upcoming":
                sched.status = "due"
                _create_unique_reminder_notification(
                    patient,
                    f"Medicine Due: {med_name}",
                    f"{med_name} ({dosage}) is due at {sched.scheduled_datetime.strftime('%H:%M')} ({sched.medicine.food_instructions or 'Follow instructions'}).",
                    "medicine",
                    "info",
                )
            due_reminders.append(sched.to_dict())

    # Upcoming appointment reminders within 48 hours
    upcoming_appts = Appointment.query.filter(
        Appointment.patient_id == patient.id,
        Appointment.status == "upcoming",
        Appointment.appointment_date >= today,
        Appointment.appointment_date <= today + timedelta(days=2),
    ).all()
    for appt in upcoming_appts:
        _create_unique_reminder_notification(
            patient,
            f"Upcoming Appointment: Dr. {appt.doctor_name}",
            f"Scheduled on {appt.appointment_date.isoformat()} at {appt.appointment_time.strftime('%H:%M')} at {appt.hospital_or_clinic}.",
            "appointment",
            "info",
        )

    db.session.commit()
    return {
        "schedules": schedules,
        "due_reminders": due_reminders,
    }


def _create_unique_reminder_notification(
    patient: Patient,
    title: str,
    description: str,
    category: str,
    severity: str,
) -> None:
    today_start = datetime.combine(utcnow().date(), time.min)
    recipients = {patient.user_id} | {cg.id for cg in patient.caregivers}
    for uid in recipients:
        if not uid:
            continue
        exists = Notification.query.filter(
            Notification.user_id == uid,
            Notification.patient_id == patient.id,
            Notification.title == title,
            Notification.created_at >= today_start,
        ).first()
        if not exists:
            db.session.add(
                Notification(
                    user_id=uid,
                    patient_id=patient.id,
                    title=title,
                    description=description,
                    category=category,
                    severity=severity,
                )
            )
