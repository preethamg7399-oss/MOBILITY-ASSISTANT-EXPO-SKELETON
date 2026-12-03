import sys
import os
import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app import create_app
from app.extensions import db
from app.models import User, Patient, Device


@pytest.fixture
def app():
    application = create_app("testing")
    with application.app_context():
        db.create_all()
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def sample_users(app):
    with app.app_context():
        p1_user = User(
            full_name="Patient One",
            email="p1@example.com",
            role="patient",
            phone_number="1111111111",
            emergency_contact="Mom 9999999999",
        )
        p1_user.set_password("StrongPass1!")

        p2_user = User(
            full_name="Patient Two",
            email="p2@example.com",
            role="patient",
            phone_number="2222222222",
            emergency_contact="Dad 8888888888",
        )
        p2_user.set_password("StrongPass2!")

        cg_user = User(
            full_name="Caregiver One",
            email="cg@example.com",
            role="caregiver",
            phone_number="3333333333",
            emergency_contact="Clinic Desk",
        )
        cg_user.set_password("CarePass1!")

        admin_user = User(
            full_name="Admin One",
            email="admin@example.com",
            role="admin",
            phone_number="4444444444",
            emergency_contact="IT Support",
        )
        admin_user.set_password("AdminPass1!")

        db.session.add_all([p1_user, p2_user, cg_user, admin_user])
        db.session.flush()

        p1 = Patient(user_id=p1_user.id, blood_group="A+")
        p2 = Patient(user_id=p2_user.id, blood_group="B+")
        p1.caregivers.append(cg_user)
        db.session.add_all([p1, p2])
        db.session.flush()

        raw_key = "test-exo-001-secret"
        dev = Device(
            device_uid="EXO-TEST-01",
            name="AUTO EXPO CALLETON EXOSKELETON",
            patient_id=p1.id,
            api_key_hash=Device.hash_api_key(raw_key),
            api_key_prefix=raw_key[:12],
        )
        db.session.add(dev)
        db.session.commit()

        return {
            "p1_user_id": p1_user.id,
            "p1_id": p1.id,
            "p2_user_id": p2_user.id,
            "p2_id": p2.id,
            "cg_user_id": cg_user.id,
            "admin_user_id": admin_user.id,
            "device_uid": dev.device_uid,
            "device_key": raw_key,
        }
