if __name__ == "__main__":
    import os
    import sys

    _project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if _project_root not in sys.path:
        sys.path.insert(0, _project_root)

from app.models.user import User, utcnow
from app.models.patient import Patient, caregiver_assignments
from app.models.health import (
    HealthRecord,
    InjuryRecord,
    Appointment,
    PatientDiagnosis,
    PatientAllergy,
)
from app.models.medicine import Medicine, MedicineSchedule
from app.models.activity import ActivityRecord
from app.models.device import Device, DeviceReading
from app.models.notification import Notification
from app.models.calleton import (
    DeviceEvent,
    EmergencyAlert,
    TransmissionQueueItem,
    DeliveryAcknowledgement,
    AccessLog,
    NetworkEvent,
    SimulationRun,
    DeviceReassignmentLog,
    PrivopsTestReport,
)

__all__ = [
    "User",
    "Patient",
    "caregiver_assignments",
    "HealthRecord",
    "InjuryRecord",
    "Appointment",
    "PatientDiagnosis",
    "PatientAllergy",
    "Medicine",
    "MedicineSchedule",
    "ActivityRecord",
    "Device",
    "DeviceReading",
    "Notification",
    "DeviceEvent",
    "EmergencyAlert",
    "TransmissionQueueItem",
    "DeliveryAcknowledgement",
    "AccessLog",
    "NetworkEvent",
    "SimulationRun",
    "DeviceReassignmentLog",
    "PrivopsTestReport",
    "utcnow",
]

if __name__ == "__main__":
    import socket
    from app import create_app

    host = os.environ.get("FLASK_HOST", "127.0.0.1")
    port = int(os.environ.get("FLASK_PORT", "5000"))
    already_running = False
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            already_running = sock.connect_ex((host, port)) == 0
    except OSError:
        already_running = False

    if already_running:
        print(f"Mobility Assistant is already running at http://{host}:{port}")
    else:
        app = create_app(os.environ.get("FLASK_ENV", "development"))
        app.run(host=host, port=port, debug=app.config.get("DEBUG", True))
