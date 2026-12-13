import hashlib
import secrets
from app.extensions import db
from app.models.user import utcnow


class Device(db.Model):
    __tablename__ = "devices"

    id = db.Column(db.Integer, primary_key=True)
    device_uid = db.Column(db.String(64), unique=True, nullable=False, index=True)  # e.g., EXO-001
    device_code = db.Column(db.String(40), unique=True, nullable=True, index=True)  # e.g., CAL-DEV-2001
    name = db.Column(db.String(140), nullable=False, default="AUTO EXPO CALLETON EXOSKELETON")
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id", ondelete="SET NULL"), nullable=True, index=True)
    api_key_hash = db.Column(db.String(128), nullable=False)
    api_key_prefix = db.Column(db.String(12), nullable=False)
    firmware_version = db.Column(db.String(40), nullable=False, default="ESP32-v0.1-architecture")
    connection_status = db.Column(db.String(30), nullable=False, default="simulated")  # online, offline, simulated, maintenance
    connection_type = db.Column(db.String(30), nullable=False, default="simulated")  # bluetooth, wifi, simulated, offline
    bluetooth_device_name = db.Column(db.String(120), nullable=True)
    bluetooth_device_id = db.Column(db.String(120), nullable=True)
    bluetooth_connected_at = db.Column(db.DateTime, nullable=True)
    battery_percentage = db.Column(db.Float, nullable=True, default=84.0)
    battery_voltage = db.Column(db.Float, nullable=True, default=24.6)
    motor_status = db.Column(db.String(60), nullable=False, default="Standby (Monitoring Only)")
    sensor_status = db.Column(db.String(60), nullable=False, default="18 Sensors Mapped (Simulated)")
    temperature_c = db.Column(db.Float, nullable=True, default=35.8)
    vibration_level = db.Column(db.Float, nullable=True, default=0.18)
    fault_status = db.Column(db.String(80), nullable=False, default="Normal")
    charging_status = db.Column(db.String(40), nullable=False, default="Discharging (In Use)")
    last_sequence_number = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    last_sync_at = db.Column(db.DateTime, nullable=True, default=utcnow)
    is_simulated_mode = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    patient = db.relationship("Patient", back_populates="devices")
    readings = db.relationship("DeviceReading", back_populates="device", cascade="all, delete-orphan", lazy="dynamic")

    @staticmethod
    def hash_api_key(raw_key: str) -> str:
        return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

    @classmethod
    def generate_credentials(cls) -> tuple[str, str, str]:
        raw_key = f"exo_live_{secrets.token_urlsafe(24)}"
        return raw_key, cls.hash_api_key(raw_key), raw_key[:12]

    def verify_api_key(self, raw_key: str) -> bool:
        if not raw_key or not self.api_key_hash:
            return False
        return secrets.compare_digest(self.api_key_hash, self.hash_api_key(raw_key))

    @classmethod
    def generate_next_device_code(cls) -> str:
        """Generate a unique permanent CAL-DEV-XXXX device ID starting from 2001."""
        max_num = 2000
        existing = db.session.query(cls.device_code).filter(cls.device_code.like("CAL-DEV-%")).all()
        for (code,) in existing:
            if not code:
                continue
            try:
                num = int(code.split("CAL-DEV-")[-1])
                if num > max_num:
                    max_num = num
            except ValueError:
                continue
        candidate = f"CAL-DEV-{max_num + 1}"
        while cls.query.filter_by(device_code=candidate).first() is not None:
            max_num += 1
            candidate = f"CAL-DEV-{max_num + 1}"
        return candidate

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "device_uid": self.device_uid,
            "device_code": self.device_code or f"CAL-DEV-{2000 + self.id}",
            "name": self.name,
            "patient_id": self.patient_id,
            "api_key_prefix": self.api_key_prefix,
            "firmware_version": self.firmware_version,
            "connection_status": self.connection_status,
            "connection_type": self.connection_type,
            "bluetooth_device_name": self.bluetooth_device_name,
            "bluetooth_device_id": self.bluetooth_device_id,
            "bluetooth_connected_at": self.bluetooth_connected_at.isoformat() if self.bluetooth_connected_at else None,
            "battery_percentage": self.battery_percentage,
            "battery_voltage": self.battery_voltage,
            "motor_status": self.motor_status,
            "sensor_status": self.sensor_status,
            "temperature_c": self.temperature_c,
            "vibration_level": self.vibration_level,
            "fault_status": self.fault_status,
            "charging_status": self.charging_status,
            "last_sequence_number": self.last_sequence_number,
            "is_active": self.is_active,
            "last_sync_at": self.last_sync_at.isoformat() if self.last_sync_at else None,
            "is_simulated_mode": self.is_simulated_mode,
        }


class DeviceReading(db.Model):
    __tablename__ = "device_readings"

    id = db.Column(db.Integer, primary_key=True)
    device_id = db.Column(db.Integer, db.ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    reading_type = db.Column(db.String(60), nullable=False, index=True)
    sensor_name = db.Column(db.String(80), nullable=True)
    value = db.Column(db.Float, nullable=False)
    unit = db.Column(db.String(30), nullable=False)
    payload_json = db.Column(db.Text, nullable=True)
    is_simulated = db.Column(db.Boolean, nullable=False, default=True)
    recorded_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    device = db.relationship("Device", back_populates="readings")
    patient = db.relationship("Patient", back_populates="device_readings")

    # Supported reading types aligned with the 18-sensor prototype specification
    SUPPORTED_READING_TYPES = {
        "left_hip_angle": ("Left Hip Joint Encoder", "degrees"),
        "right_hip_angle": ("Right Hip Joint Encoder", "degrees"),
        "left_knee_angle": ("Left Knee Joint Encoder", "degrees"),
        "right_knee_angle": ("Right Knee Joint Encoder", "degrees"),
        "knee_angle": ("Knee Joint Encoder", "degrees"),
        "hip_angle": ("Hip Joint Encoder", "degrees"),
        "waist_imu_pitch": ("Waist IMU Sensor", "degrees"),
        "waist_imu_roll": ("Waist IMU Sensor", "degrees"),
        "left_thigh_imu": ("Left Thigh IMU Sensor", "m/s2"),
        "right_thigh_imu": ("Right Thigh IMU Sensor", "m/s2"),
        "left_heel_pressure": ("Left Heel Foot-Pressure Sensor", "kPa"),
        "left_forefoot_pressure": ("Left Forefoot Foot-Pressure Sensor", "kPa"),
        "right_heel_pressure": ("Right Heel Foot-Pressure Sensor", "kPa"),
        "right_forefoot_pressure": ("Right Forefoot Foot-Pressure Sensor", "kPa"),
        "left_hip_motor_current": ("Left Hip Motor-Current Sensor", "A"),
        "right_hip_motor_current": ("Right Hip Motor-Current Sensor", "A"),
        "left_knee_motor_current": ("Left Knee Motor-Current Sensor", "A"),
        "right_knee_motor_current": ("Right Knee Motor-Current Sensor", "A"),
        "battery_voltage": ("Battery Voltage/Current Sensor", "V"),
        "battery_percentage": ("Battery Voltage/Current Sensor", "%"),
        "ppg_heart_rate": ("PPG Heart-Rate/SpO2 Sensor", "BPM"),
        "ppg_spo2": ("PPG Heart-Rate/SpO2 Sensor", "%"),
        "skin_temperature": ("Temperature Sensor", "C"),
    }

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "device_id": self.device_id,
            "device_uid": self.device.device_uid if self.device else None,
            "patient_id": self.patient_id,
            "reading_type": self.reading_type,
            "sensor_name": self.sensor_name,
            "value": self.value,
            "unit": self.unit,
            "is_simulated": self.is_simulated,
            "recorded_at": self.recorded_at.isoformat() if self.recorded_at else None,
        }
