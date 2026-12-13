import json
from app.extensions import db
from app.models.user import utcnow
from config import Config


caregiver_assignments = db.Table(
    "caregiver_assignments",
    db.Column("caregiver_user_id", db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    db.Column("patient_id", db.Integer, db.ForeignKey("patients.id", ondelete="CASCADE"), primary_key=True),
    db.Column("assigned_at", db.DateTime, nullable=False, default=utcnow),
)


class Patient(db.Model):
    __tablename__ = "patients"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False, index=True)
    patient_code = db.Column(db.String(40), unique=True, nullable=True, index=True)
    age = db.Column(db.Integer, nullable=True)
    gender = db.Column(db.String(30), nullable=True)
    blood_group = db.Column(db.String(10), nullable=True)
    height_cm = db.Column(db.Float, nullable=True)
    weight_kg = db.Column(db.Float, nullable=True)
    mobility_level = db.Column(db.String(60), nullable=True, default="Assisted Lower-Body Mobility")
    primary_condition = db.Column(db.String(200), nullable=True)
    physician_name = db.Column(db.String(120), nullable=True)
    physician_contact = db.Column(db.String(80), nullable=True)
    is_synthetic = db.Column(db.Boolean, nullable=False, default=False, index=True)
    alert_thresholds_json = db.Column(db.Text, nullable=False, default=lambda: json.dumps(Config.DEFAULT_THRESHOLDS))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    user = db.relationship("User", back_populates="patient_profile", foreign_keys=[user_id])
    caregivers = db.relationship("User", secondary=caregiver_assignments, back_populates="assigned_patients")
    health_records = db.relationship("HealthRecord", back_populates="patient", cascade="all, delete-orphan", lazy="dynamic")
    medicines = db.relationship("Medicine", back_populates="patient", cascade="all, delete-orphan", lazy="dynamic")
    medicine_schedules = db.relationship("MedicineSchedule", back_populates="patient", cascade="all, delete-orphan", lazy="dynamic")
    injury_records = db.relationship("InjuryRecord", back_populates="patient", cascade="all, delete-orphan", lazy="dynamic")
    appointments = db.relationship("Appointment", back_populates="patient", cascade="all, delete-orphan", lazy="dynamic")
    activity_records = db.relationship("ActivityRecord", back_populates="patient", cascade="all, delete-orphan", lazy="dynamic")
    devices = db.relationship("Device", back_populates="patient", lazy="dynamic")
    device_readings = db.relationship("DeviceReading", back_populates="patient", cascade="all, delete-orphan", lazy="dynamic")
    diagnoses = db.relationship("PatientDiagnosis", back_populates="patient", cascade="all, delete-orphan", lazy="dynamic")
    allergies = db.relationship("PatientAllergy", back_populates="patient", cascade="all, delete-orphan", lazy="dynamic")

    def get_thresholds(self) -> dict:
        base = dict(Config.DEFAULT_THRESHOLDS)
        if self.alert_thresholds_json:
            try:
                loaded = json.loads(self.alert_thresholds_json)
                if isinstance(loaded, dict):
                    base.update(loaded)
            except ValueError:
                pass
        return base

    def set_thresholds(self, updates: dict) -> None:
        current = self.get_thresholds()
        for key, val in updates.items():
            if key in Config.DEFAULT_THRESHOLDS and val is not None:
                current[key] = float(val) if isinstance(Config.DEFAULT_THRESHOLDS[key], float) else int(float(val))
        self.alert_thresholds_json = json.dumps(current)

    @classmethod
    def generate_next_patient_code(cls) -> str:
        """Generate a unique permanent CAL-PAT-XXXX patient ID starting from 1001."""
        max_num = 1000
        existing = db.session.query(cls.patient_code).filter(cls.patient_code.like("CAL-PAT-%")).all()
        for (code,) in existing:
            if not code:
                continue
            try:
                num = int(code.split("CAL-PAT-")[-1])
                if num > max_num:
                    max_num = num
            except ValueError:
                continue
        candidate = f"CAL-PAT-{max_num + 1}"
        while cls.query.filter_by(patient_code=candidate).first() is not None:
            max_num += 1
            candidate = f"CAL-PAT-{max_num + 1}"
        return candidate

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "patient_code": self.patient_code or f"CAL-PAT-{1000 + self.id}",
            "full_name": self.user.full_name if self.user else None,
            "email": self.user.email if self.user else None,
            "age": self.age,
            "gender": self.gender,
            "date_of_birth": self.user.date_of_birth.isoformat() if self.user and self.user.date_of_birth else None,
            "phone_number": self.user.phone_number if self.user else None,
            "emergency_contact": self.user.emergency_contact if self.user else None,
            "blood_group": self.blood_group,
            "height_cm": self.height_cm,
            "weight_kg": self.weight_kg,
            "mobility_level": self.mobility_level,
            "primary_condition": self.primary_condition,
            "physician_name": self.physician_name,
            "physician_contact": self.physician_contact,
            "is_synthetic": self.is_synthetic,
            "alert_thresholds": self.get_thresholds(),
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
