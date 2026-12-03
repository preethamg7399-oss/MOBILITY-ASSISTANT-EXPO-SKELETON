from app.extensions import db
from app.models.user import utcnow


class Medicine(db.Model):
    __tablename__ = "medicines"

    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    created_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    name = db.Column(db.String(140), nullable=False)
    dosage = db.Column(db.String(80), nullable=False)
    frequency = db.Column(db.String(80), nullable=False)  # e.g. Once daily, Twice daily, As directed
    scheduled_time = db.Column(db.String(40), nullable=False)  # e.g. "08:00" or "08:00, 20:00"
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=True)
    instructions = db.Column(db.Text, nullable=True)
    food_instructions = db.Column(db.String(100), nullable=True)  # Before food, After food, With meal, Independent
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    patient = db.relationship("Patient", back_populates="medicines")
    schedules = db.relationship("MedicineSchedule", back_populates="medicine", cascade="all, delete-orphan", lazy="dynamic")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "patient_id": self.patient_id,
            "name": self.name,
            "dosage": self.dosage,
            "frequency": self.frequency,
            "scheduled_time": self.scheduled_time,
            "start_date": self.start_date.isoformat() if self.start_date else None,
            "end_date": self.end_date.isoformat() if self.end_date else None,
            "instructions": self.instructions,
            "food_instructions": self.food_instructions,
            "is_active": self.is_active,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class MedicineSchedule(db.Model):
    __tablename__ = "medicine_schedules"

    id = db.Column(db.Integer, primary_key=True)
    medicine_id = db.Column(db.Integer, db.ForeignKey("medicines.id", ondelete="CASCADE"), nullable=False, index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    scheduled_datetime = db.Column(db.DateTime, nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False, default="upcoming", index=True)  # upcoming, due, taken, missed
    taken_at = db.Column(db.DateTime, nullable=True)
    notes = db.Column(db.String(250), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    medicine = db.relationship("Medicine", back_populates="schedules")
    patient = db.relationship("Patient", back_populates="medicine_schedules")

    VALID_STATUSES = ("upcoming", "due", "taken", "missed")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "medicine_id": self.medicine_id,
            "medicine_name": self.medicine.name if self.medicine else None,
            "dosage": self.medicine.dosage if self.medicine else None,
            "food_instructions": self.medicine.food_instructions if self.medicine else None,
            "patient_id": self.patient_id,
            "scheduled_datetime": self.scheduled_datetime.isoformat() if self.scheduled_datetime else None,
            "status": self.status,
            "taken_at": self.taken_at.isoformat() if self.taken_at else None,
            "notes": self.notes,
        }
