from app.extensions import db
from app.models.user import utcnow


class HealthRecord(db.Model):
    __tablename__ = "health_records"

    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    recorded_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    parameter_type = db.Column(db.String(40), nullable=False, index=True)
    # Supported: heart_rate, blood_pressure, spo2, temperature, blood_glucose_fasting, blood_glucose_post_meal, irregular_heartbeat
    value_primary = db.Column(db.Float, nullable=True)
    value_secondary = db.Column(db.Float, nullable=True)  # Used for diastolic BP
    unit = db.Column(db.String(20), nullable=True)
    source = db.Column(db.String(40), nullable=False, default="manual", index=True)
    # Supported sources: manual, caregiver, sensor_simulated, sensor_device
    symptoms = db.Column(db.String(300), nullable=True)  # Irregular heartbeat symptom log
    notes = db.Column(db.Text, nullable=True)
    is_simulated = db.Column(db.Boolean, nullable=False, default=False)
    recorded_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    patient = db.relationship("Patient", back_populates="health_records")
    recorded_by = db.relationship("User", foreign_keys=[recorded_by_user_id])

    VALID_PARAMETERS = (
        "heart_rate",
        "blood_pressure",
        "spo2",
        "temperature",
        "blood_glucose_fasting",
        "blood_glucose_post_meal",
        "irregular_heartbeat",
    )

    VALID_SOURCES = ("manual", "caregiver", "sensor_simulated", "sensor_device")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "patient_id": self.patient_id,
            "recorded_by_user_id": self.recorded_by_user_id,
            "recorded_by_name": self.recorded_by.full_name if self.recorded_by else None,
            "parameter_type": self.parameter_type,
            "value_primary": self.value_primary,
            "value_secondary": self.value_secondary,
            "unit": self.unit,
            "source": self.source,
            "symptoms": self.symptoms,
            "notes": self.notes,
            "is_simulated": self.is_simulated,
            "recorded_at": self.recorded_at.isoformat() if self.recorded_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class InjuryRecord(db.Model):
    __tablename__ = "injury_records"

    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    created_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    title = db.Column(db.String(160), nullable=False)
    injury_date = db.Column(db.Date, nullable=False, index=True)
    description = db.Column(db.Text, nullable=False)
    treatment_info = db.Column(db.Text, nullable=True)
    doctor_instructions = db.Column(db.Text, nullable=True)
    medical_history = db.Column(db.Text, nullable=True)
    recovery_notes = db.Column(db.Text, nullable=True)
    follow_up_info = db.Column(db.String(250), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    patient = db.relationship("Patient", back_populates="injury_records")
    created_by = db.relationship("User", foreign_keys=[created_by_user_id])

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "patient_id": self.patient_id,
            "title": self.title,
            "injury_date": self.injury_date.isoformat() if self.injury_date else None,
            "description": self.description,
            "treatment_info": self.treatment_info,
            "doctor_instructions": self.doctor_instructions,
            "medical_history": self.medical_history,
            "recovery_notes": self.recovery_notes,
            "follow_up_info": self.follow_up_info,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class Appointment(db.Model):
    __tablename__ = "appointments"

    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    created_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    doctor_name = db.Column(db.String(120), nullable=False)
    appointment_date = db.Column(db.Date, nullable=False, index=True)
    appointment_time = db.Column(db.Time, nullable=False)
    hospital_or_clinic = db.Column(db.String(160), nullable=False)
    notes = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(20), nullable=False, default="upcoming", index=True)  # upcoming, completed, cancelled
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    patient = db.relationship("Patient", back_populates="appointments")
    created_by = db.relationship("User", foreign_keys=[created_by_user_id])

    VALID_STATUSES = ("upcoming", "completed", "cancelled")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "patient_id": self.patient_id,
            "doctor_name": self.doctor_name,
            "appointment_date": self.appointment_date.isoformat() if self.appointment_date else None,
            "appointment_time": self.appointment_time.strftime("%H:%M") if self.appointment_time else None,
            "hospital_or_clinic": self.hospital_or_clinic,
            "notes": self.notes,
            "status": self.status,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class PatientDiagnosis(db.Model):
    __tablename__ = "patient_diagnoses"

    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    disease_name = db.Column(db.String(160), nullable=False)
    condition_type = db.Column(db.String(40), nullable=False, default="diagnosis")  # disease, chronic, diagnosis
    diagnosis_date = db.Column(db.Date, nullable=True, index=True)
    severity = db.Column(db.String(30), nullable=False, default="moderate")
    status = db.Column(db.String(30), nullable=False, default="active")  # active, managed, resolved
    diagnosed_by = db.Column(db.String(120), nullable=True)
    treatment_summary = db.Column(db.Text, nullable=True)
    hospitalization_info = db.Column(db.Text, nullable=True)
    notes = db.Column(db.Text, nullable=True)
    is_simulated = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    patient = db.relationship("Patient", back_populates="diagnoses")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "patient_id": self.patient_id,
            "disease_name": self.disease_name,
            "condition_type": self.condition_type,
            "diagnosis_date": self.diagnosis_date.isoformat() if self.diagnosis_date else None,
            "severity": self.severity,
            "status": self.status,
            "diagnosed_by": self.diagnosed_by,
            "treatment_summary": self.treatment_summary,
            "hospitalization_info": self.hospitalization_info,
            "notes": self.notes,
            "is_simulated": self.is_simulated,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class PatientAllergy(db.Model):
    __tablename__ = "patient_allergies"

    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    allergen = db.Column(db.String(120), nullable=False)
    reaction = db.Column(db.String(200), nullable=False)
    severity = db.Column(db.String(30), nullable=False, default="moderate")
    notes = db.Column(db.Text, nullable=True)
    is_simulated = db.Column(db.Boolean, nullable=False, default=True)
    recorded_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    patient = db.relationship("Patient", back_populates="allergies")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "patient_id": self.patient_id,
            "allergen": self.allergen,
            "reaction": self.reaction,
            "severity": self.severity,
            "notes": self.notes,
            "is_simulated": self.is_simulated,
            "recorded_at": self.recorded_at.isoformat() if self.recorded_at else None,
        }
