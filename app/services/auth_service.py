from functools import wraps
from flask import abort, session, request, jsonify
from flask_login import current_user
from app.extensions import db
from app.models import Patient, User


def role_required(*roles: str):
    """Enforce backend role-based access control for web routes and API endpoints."""

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not current_user.is_authenticated:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Authentication required."}), 401
                abort(401)
            if current_user.role not in roles:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Forbidden: insufficient role permissions."}), 403
                abort(403)
            return fn(*args, **kwargs)

        return wrapper

    return decorator


def get_accessible_patients(user: User) -> list[Patient]:
    """Return patients the given user is authorized to view/manage."""
    if not user or not user.is_authenticated:
        return []
    if user.role == "admin":
        return Patient.query.order_by(Patient.id.asc()).all()
    if user.role in ("caregiver", "doctor"):
        return list(user.assigned_patients)
    if user.role == "patient" and user.patient_profile:
        return [user.patient_profile]
    return []


def can_access_patient(user: User, patient_id: int) -> bool:
    """Strictly verify whether user is authorized to access patient_id."""
    if not user or not user.is_authenticated or patient_id is None:
        return False
    if user.role == "admin":
        return db.session.get(Patient, int(patient_id)) is not None
    if user.role == "patient":
        return user.patient_profile is not None and user.patient_profile.id == int(patient_id)
    if user.role in ("caregiver", "doctor"):
        return any(p.id == int(patient_id) for p in user.assigned_patients)
    return False


def resolve_active_patient(user: User, requested_patient_id: int | None = None) -> Patient | None:
    """
    Resolve which patient record should be displayed for the logged-in user.
    Enforces strict patient isolation: a patient can never switch to another patient.
    """
    if not user or not user.is_authenticated:
        return None
    if user.role == "patient":
        return user.patient_profile

    accessible = get_accessible_patients(user)
    if not accessible:
        return None

    candidate_id = requested_patient_id or session.get("active_patient_id")
    if candidate_id:
        for patient in accessible:
            if patient.id == int(candidate_id):
                session["active_patient_id"] = patient.id
                return patient

    session["active_patient_id"] = accessible[0].id
    return accessible[0]
