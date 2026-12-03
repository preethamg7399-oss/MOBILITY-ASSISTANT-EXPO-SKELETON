import json
import random
from datetime import datetime
from app.extensions import db
from app.models import Device, DeviceReading, utcnow


# 18-Sensor Prototype Architecture Specification
SENSOR_INVENTORY = [
    {"index": 1, "group": "IMU Sensors (3)", "name": "Waist IMU Sensor", "reading_type": "waist_imu_pitch", "unit": "degrees", "measures": "Waist pitch/roll orientation, acceleration & angular velocity"},
    {"index": 2, "group": "IMU Sensors (3)", "name": "Left Thigh IMU Sensor", "reading_type": "left_thigh_imu", "unit": "m/s2", "measures": "Left thigh acceleration & angular velocity"},
    {"index": 3, "group": "IMU Sensors (3)", "name": "Right Thigh IMU Sensor", "reading_type": "right_thigh_imu", "unit": "m/s2", "measures": "Right thigh acceleration & angular velocity"},
    {"index": 4, "group": "Joint Encoders (4)", "name": "Left Hip Joint Encoder", "reading_type": "left_hip_angle", "unit": "degrees", "measures": "Left hip flexion/extension joint position"},
    {"index": 5, "group": "Joint Encoders (4)", "name": "Right Hip Joint Encoder", "reading_type": "right_hip_angle", "unit": "degrees", "measures": "Right hip flexion/extension joint position"},
    {"index": 6, "group": "Joint Encoders (4)", "name": "Left Knee Joint Encoder", "reading_type": "left_knee_angle", "unit": "degrees", "measures": "Left knee flexion/extension joint position"},
    {"index": 7, "group": "Joint Encoders (4)", "name": "Right Knee Joint Encoder", "reading_type": "right_knee_angle", "unit": "degrees", "measures": "Right knee flexion/extension joint position"},
    {"index": 8, "group": "Foot-Pressure Sensors (4)", "name": "Left Heel Pressure Sensor", "reading_type": "left_heel_pressure", "unit": "kPa", "measures": "Left heel ground contact & loading"},
    {"index": 9, "group": "Foot-Pressure Sensors (4)", "name": "Left Forefoot Pressure Sensor", "reading_type": "left_forefoot_pressure", "unit": "kPa", "measures": "Left forefoot loading & push-off"},
    {"index": 10, "group": "Foot-Pressure Sensors (4)", "name": "Right Heel Pressure Sensor", "reading_type": "right_heel_pressure", "unit": "kPa", "measures": "Right heel ground contact & loading"},
    {"index": 11, "group": "Foot-Pressure Sensors (4)", "name": "Right Forefoot Pressure Sensor", "reading_type": "right_forefoot_pressure", "unit": "kPa", "measures": "Right forefoot loading & push-off"},
    {"index": 12, "group": "Motor-Current Sensors (4)", "name": "Left Hip Motor-Current Sensor", "reading_type": "left_hip_motor_current", "unit": "A", "measures": "Left hip actuator electrical current"},
    {"index": 13, "group": "Motor-Current Sensors (4)", "name": "Right Hip Motor-Current Sensor", "reading_type": "right_hip_motor_current", "unit": "A", "measures": "Right hip actuator electrical current"},
    {"index": 14, "group": "Motor-Current Sensors (4)", "name": "Left Knee Motor-Current Sensor", "reading_type": "left_knee_motor_current", "unit": "A", "measures": "Left knee actuator electrical current"},
    {"index": 15, "group": "Motor-Current Sensors (4)", "name": "Right Knee Motor-Current Sensor", "reading_type": "right_knee_motor_current", "unit": "A", "measures": "Right knee actuator electrical current"},
    {"index": 16, "group": "Power Sensor (1)", "name": "Battery Voltage/Current Sensor", "reading_type": "battery_voltage", "unit": "V", "measures": "Pack voltage and discharge current"},
    {"index": 17, "group": "Physiological Sensor (1)", "name": "PPG Heart-Rate / SpO2 Sensor", "reading_type": "ppg_heart_rate", "unit": "BPM", "measures": "Pulse rate and SpO2 optical reading"},
    {"index": 18, "group": "Thermal Sensor (1)", "name": "Temperature Sensor", "reading_type": "skin_temperature", "unit": "C", "measures": "Surface/ambient temperature"},
]


def get_latest_device_snapshot(device: Device) -> dict:
    """Return the latest reading per reading_type for the device dashboard."""
    latest_map: dict[str, dict] = {}
    if not device:
        return latest_map

    for r_type in DeviceReading.SUPPORTED_READING_TYPES:
        rec = (
            DeviceReading.query.filter_by(device_id=device.id, reading_type=r_type)
            .order_by(DeviceReading.recorded_at.desc())
            .first()
        )
        if rec:
            latest_map[r_type] = rec.to_dict()
    return latest_map


def generate_simulated_telemetry(device: Device) -> list[DeviceReading]:
    """
    Generate a clearly-marked simulated telemetry snapshot across the 18-sensor architecture.
    Used strictly for software demonstration until physical ESP32 hardware is connected.
    """
    if not device or not device.patient_id:
        return []

    now = utcnow()
    sample_values = {
        "left_hip_angle": round(random.uniform(12.0, 28.0), 1),
        "right_hip_angle": round(random.uniform(10.0, 26.0), 1),
        "left_knee_angle": round(random.uniform(18.0, 44.0), 1),
        "right_knee_angle": round(random.uniform(16.0, 42.0), 1),
        "waist_imu_pitch": round(random.uniform(-3.5, 4.5), 1),
        "waist_imu_roll": round(random.uniform(-2.5, 2.5), 1),
        "left_thigh_imu": round(random.uniform(9.5, 11.4), 2),
        "right_thigh_imu": round(random.uniform(9.6, 11.5), 2),
        "left_heel_pressure": round(random.uniform(22.0, 58.0), 1),
        "left_forefoot_pressure": round(random.uniform(18.0, 50.0), 1),
        "right_heel_pressure": round(random.uniform(20.0, 56.0), 1),
        "right_forefoot_pressure": round(random.uniform(19.0, 52.0), 1),
        "left_hip_motor_current": round(random.uniform(1.1, 2.6), 2),
        "right_hip_motor_current": round(random.uniform(1.0, 2.5), 2),
        "left_knee_motor_current": round(random.uniform(0.9, 2.2), 2),
        "right_knee_motor_current": round(random.uniform(0.9, 2.3), 2),
        "battery_voltage": round(random.uniform(23.8, 25.1), 2),
        "battery_percentage": round(random.uniform(74.0, 88.0), 1),
        "ppg_heart_rate": round(random.uniform(72.0, 86.0), 0),
        "ppg_spo2": round(random.uniform(96.0, 99.0), 1),
        "skin_temperature": round(random.uniform(36.4, 37.0), 1),
    }

    created: list[DeviceReading] = []
    for r_type, val in sample_values.items():
        sensor_name, unit = DeviceReading.SUPPORTED_READING_TYPES[r_type]
        reading = DeviceReading(
            device_id=device.id,
            patient_id=device.patient_id,
            reading_type=r_type,
            sensor_name=sensor_name,
            value=val,
            unit=unit,
            payload_json=json.dumps({"simulated": True, "source": "demo_generator"}),
            is_simulated=True,
            recorded_at=now,
        )
        db.session.add(reading)
        created.append(reading)

    device.battery_percentage = sample_values["battery_percentage"]
    device.battery_voltage = sample_values["battery_voltage"]
    device.connection_status = "simulated"
    device.connection_type = "simulated"
    device.is_simulated_mode = True
    device.sensor_status = "18 Sensors Mapped (Simulated Demo)"
    device.last_sync_at = now
    db.session.commit()
    return created


def validate_esp32_reading(payload: dict) -> tuple[bool, str | None]:
    """Validate incoming ESP32 JSON reading structure and physical bounds."""
    if not isinstance(payload, dict):
        return False, "Payload must be a JSON object."

    r_type = payload.get("reading_type")
    if r_type not in DeviceReading.SUPPORTED_READING_TYPES:
        return False, f"Unsupported reading_type '{r_type}'."

    try:
        val = float(payload.get("value"))
    except (TypeError, ValueError):
        return False, "Field 'value' must be numeric."

    if val != val:  # NaN check
        return False, "Field 'value' cannot be NaN."

    # Basic physical plausibility checks per sensor category
    if "angle" in r_type and not (-45 <= val <= 165):
        return False, "Joint angle out of plausible physical bounds (-45 to 165 deg)."
    if "battery_percentage" == r_type and not (0 <= val <= 100):
        return False, "Battery percentage must be between 0 and 100."
    if "ppg_heart_rate" == r_type and not (25 <= val <= 240):
        return False, "PPG heart rate out of plausible bounds (25 to 240 BPM)."
    if "ppg_spo2" == r_type and not (50 <= val <= 100):
        return False, "PPG SpO2 must be between 50 and 100%."

    recorded_at = payload.get("recorded_at")
    if recorded_at:
        try:
            datetime.fromisoformat(recorded_at.replace("Z", "+00:00"))
        except ValueError:
            return False, "Invalid ISO-8601 timestamp in 'recorded_at'."

    return True, None
