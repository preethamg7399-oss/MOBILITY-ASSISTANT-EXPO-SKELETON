from datetime import datetime, timezone
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from app.extensions import db


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="patient", index=True)  # patient, caregiver, admin
    date_of_birth = db.Column(db.Date, nullable=True)
    phone_number = db.Column(db.String(30), nullable=True)
    emergency_contact = db.Column(db.String(150), nullable=True)
    is_active_account = db.Column(db.Boolean, nullable=False, default=True)
    reset_token_hint = db.Column(db.String(120), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    patient_profile = db.relationship(
        "Patient",
        back_populates="user",
        uselist=False,
        foreign_keys="Patient.user_id",
        cascade="all, delete-orphan",
    )
    assigned_patients = db.relationship(
        "Patient",
        secondary="caregiver_assignments",
        back_populates="caregivers",
    )
    notifications = db.relationship(
        "Notification",
        back_populates="user",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )

    VALID_ROLES = ("patient", "doctor", "caregiver", "admin")

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    @property
    def is_active(self) -> bool:
        return self.is_active_account

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "full_name": self.full_name,
            "email": self.email,
            "role": self.role,
            "date_of_birth": self.date_of_birth.isoformat() if self.date_of_birth else None,
            "phone_number": self.phone_number,
            "emergency_contact": self.emergency_contact,
            "is_active": self.is_active_account,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
