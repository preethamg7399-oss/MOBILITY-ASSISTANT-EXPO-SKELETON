from app.extensions import db
from app.models.user import utcnow


class ActivityRecord(db.Model):
    __tablename__ = "activity_records"

    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    activity_type = db.Column(db.String(40), nullable=False, index=True)
    duration_minutes = db.Column(db.Integer, nullable=False, default=0)
    steps = db.Column(db.Integer, nullable=False, default=0)
    estimated_distance_m = db.Column(db.Float, nullable=False, default=0.0)
    estimated_calories = db.Column(db.Float, nullable=False, default=0.0)
    confidence_pct = db.Column(db.Float, nullable=True)
    source = db.Column(db.String(40), nullable=False, default="manual")
    # manual, simulated, rule_based_classifier, sensor
    is_experimental = db.Column(db.Boolean, nullable=False, default=False)
    is_simulated = db.Column(db.Boolean, nullable=False, default=False)
    notes = db.Column(db.String(250), nullable=True)
    recorded_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    patient = db.relationship("Patient", back_populates="activity_records")

    SUPPORTED_ACTIVITIES = (
        "sitting",
        "standing",
        "walking",
        "running",
        "playing",
        "cycling",
        "climbing_stairs",
        "resting",
        "sleeping",
        "possible_fall",
    )

    EXPERIMENTAL_ACTIVITIES = ("running", "climbing_stairs", "playing", "cycling")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "patient_id": self.patient_id,
            "activity_type": self.activity_type,
            "duration_minutes": self.duration_minutes,
            "steps": self.steps,
            "estimated_distance_m": self.estimated_distance_m,
            "estimated_calories": self.estimated_calories,
            "confidence_pct": self.confidence_pct,
            "source": self.source,
            "is_experimental": self.is_experimental,
            "is_simulated": self.is_simulated,
            "notes": self.notes,
            "recorded_at": self.recorded_at.isoformat() if self.recorded_at else None,
        }
