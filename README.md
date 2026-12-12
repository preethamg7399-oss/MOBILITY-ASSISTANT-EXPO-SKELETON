# CALLETON – Intelligent Assistive Mobility, Health Monitoring & Offline Communication Platform

**Modules:**
1. **CALLETON** — Assistive mobility, patient vitals, sensor validation, local offline emergency warnings, and multi-device exoskeleton monitoring (`EXO-001`, `EXO-002`).
2. **WINS (Window Intelligence and Network Scheduling System)** — Offline-first SQLite buffering, 5-level multi-factor priority scheduling (`P0–P4`), adaptive chunk transmission, chunk-boundary emergency preemption, smart summary packaging, flood control, and idempotent ACK recovery without future-window knowledge.
3. **PRIVOPS** — Role-based access control (`doctor`, `caregiver`, `patient`, `admin`), SHA-256 device authentication, sequence-number replay detection, and patient access audit logging.

---

## 1. Overview & Safety Boundaries

**CALLETON** upgrades the existing Mobility Assistant platform using **Flask + FastAPI + SQLAlchemy + SQLite/PostgreSQL + Bootstrap 5 Dark Dashboard + Chart.js**.

### Important Clinical & Hardware Disclaimers
- **Monitoring & Information Only:** This web platform **never** sends motor-activation commands to human-worn exoskeleton actuators. Motor safety, torque limits, joint limits, and emergency stops operate exclusively on the physical embedded controller (ESP32).
- **Simulated / Sample Data Transparency:** Initial demonstration values are clearly labeled as **Sample / Simulated** in the UI and database (`is_simulated=True`). They are never presented as real patient measurements.
- **Non-Diagnostic Software:** Alerts, irregular heartbeat symptom logs, and thresholds are informational tools only and do not diagnose arrhythmia or other medical conditions.
- **Sensor Scope & Limitations:** Blood pressure requires a cuff-based monitor and blood glucose requires a glucose meter or CGM; unavailable sensor readings are never fabricated.
- **Experimental Activities:** Activities such as running, stair climbing, playing, and cycling are marked experimental/informational until validated under controlled hardware conditions. The first prototype is not intended for unsupervised walking, running, stair climbing, or full body-weight support.

---

## 2. Technology Stack

- **Frontend:** HTML5, CSS3, JavaScript, Bootstrap 5, Chart.js, Font Awesome
- **Backend:** Python 3, Flask, Flask-SQLAlchemy, Flask-Login, Flask-WTF, WTForms
- **Database:** SQLite (local development) with PostgreSQL-compatible configuration via `DATABASE_URL`
- **Security:** Werkzeug password hashing, session authentication, CSRF protection (`Flask-WTF`), role-based access control (`patient`, `caregiver`, `admin`), patient data isolation, and hashed device API keys (`SHA-256`)

---

## 3. Project Structure

```text
mobility-assistant/
├── app/
│   ├── __init__.py
│   ├── extensions.py
│   ├── forms.py
│   ├── models/
│   │   ├── user.py
│   │   ├── patient.py
│   │   ├── health.py
│   │   ├── medicine.py
│   │   ├── activity.py
│   │   ├── device.py
│   │   └── notification.py
│   ├── routes/
│   │   ├── auth.py
│   │   ├── dashboard.py
│   │   ├── health.py
│   │   ├── medicines.py
│   │   ├── activities.py
│   │   ├── injuries.py
│   │   ├── appointments.py
│   │   ├── devices.py
│   │   ├── notifications.py
│   │   ├── admin.py
│   │   └── api.py
│   ├── services/
│   │   ├── auth_service.py
│   │   ├── alert_service.py
│   │   ├── reminder_service.py
│   │   ├── activity_service.py
│   │   ├── device_service.py
│   │   └── seed_service.py
│   ├── templates/
│   └── static/
├── tests/
├── config.py
├── requirements.txt
├── run.py
├── .env.example
└── README.md
```

---

## 4. Installation & Execution Instructions

### Step 1: Install Dependencies
```bash
cd mobility-assistant
pip install -r requirements.txt
```

### Step 2: Configure Environment (Optional for Local SQLite)
Copy `.env.example` to `.env` and update `SECRET_KEY` (and `DATABASE_URL` if deploying with PostgreSQL):
```bash
cp .env.example .env
```

### Step 3: Run the Application
Run the main web dashboard & REST platform:
```bash
python run.py
```
And optionally run the companion **FastAPI** REST server (`http://127.0.0.1:8000/docs`) sharing the same SQLite/PostgreSQL database:
```bash
uvicorn app.fastapi_server:fastapi_app --host 127.0.0.1 --port 8000
```
By default, the web server starts at `http://127.0.0.1:5000`, initializes the database, and seeds sample demonstration accounts on first launch.

### Demo Evaluation Accounts
| Role | Email | Password |
| :--- | :--- | :--- |
| Doctor | `doctor@calleton.demo` | `Doctor@123` |
| Patient | `patient@calleton.demo` | `Patient@123` |
| Caregiver | `caregiver@calleton.demo` | `Caregiver@123` |
| Admin | `admin@calleton.demo` | `Admin@123` |

### Step 4: Run Automated Tests
```bash
pytest tests -v
```

---

## 5. REST API Reference

### Authentication & Patient Profile
- `POST /api/register` — Register user (and create `Patient` profile when `role="patient"`)
- `POST /api/login` — Authenticate session
- `POST /api/logout` — End session
- `GET /api/patient/profile` — Fetch authorized patient profile
- `PUT /api/patient/profile` — Update authorized patient profile & alert thresholds

### Healthcare, Activity, Medicines & Records
- `GET, POST /api/health-records` — Query or create vitals / irregular heartbeat symptom logs
- `GET, POST /api/activity-records` — Query or log activity sessions
- `GET, POST /api/medicines` — Manage medicines & today's schedules
- `PUT /api/medicine-schedule/<id>/status` — Update schedule status (`upcoming`, `due`, `taken`, `missed`)
- `GET, POST /api/injury-records` — Query or log chronological injury/medical records
- `GET, POST /api/appointments` — Query or schedule appointments
- `GET, POST /api/notifications` — Query or create alerts
- `PUT /api/notifications/<id>/read` — Mark notification as read
- `GET /api/reminders/check` — Poll due medicine reminders & unread count

---

## 6. Future ESP32 Hardware Integration Guide

### Communication Architecture
`ESP32 (Wi-Fi) -> HTTPS/REST JSON -> Flask API (/api/esp32/telemetry) -> SQLite/PostgreSQL -> Dashboard`

### Device Registration & Credentials
1. Sign in as an **Admin** and open **Admin Console** (`/admin`).
2. Register a new device UID (e.g., `EXO-002`) and assign it to a patient profile.
3. Copy the generated API key (stored as a SHA-256 hash on the server). For demo unit `EXO-001`, the pre-seeded dev key is `calleton-demo-exo-001-key`.

### Request Format
Send `POST /api/esp32/telemetry` (or `POST /api/device-readings`) with headers:
```http
Content-Type: application/json
X-Device-ID: EXO-001
X-Device-Key: calle-demo-key-here
```

Single-reading JSON payload:
```json
{
  "device_id": "EXO-001",
  "patient_id": 1,
  "reading_type": "left_knee_angle",
  "value": 42.0,
  "unit": "degrees",
  "recorded_at": "2026-12-01T11:30:00"
}
```

Batch-reading JSON payload:
```json
{
  "readings": [
    {"reading_type": "left_hip_angle", "value": 18.5, "unit": "degrees"},
    {"reading_type": "right_hip_angle", "value": 16.2, "unit": "degrees"},
    {"reading_type": "left_heel_pressure", "value": 41.0, "unit": "kPa"},
    {"reading_type": "battery_percentage", "value": 82.0, "unit": "%"}
  ]
}
```

### Mapped 18-Sensor Prototype Channels
- **3 IMU Sensors:** `waist_imu_pitch`, `waist_imu_roll`, `left_thigh_imu`, `right_thigh_imu`
- **4 Joint Encoders:** `left_hip_angle`, `right_hip_angle`, `left_knee_angle`, `right_knee_angle`
- **4 Foot-Pressure Sensors:** `left_heel_pressure`, `left_forefoot_pressure`, `right_heel_pressure`, `right_forefoot_pressure`
- **4 Motor-Current Sensors:** `left_hip_motor_current`, `right_hip_motor_current`, `left_knee_motor_current`, `right_knee_motor_current`
- **1 Battery Sensor:** `battery_voltage`, `battery_percentage`
- **1 PPG HR/SpO2 Sensor:** `ppg_heart_rate`, `ppg_spo2`
- **1 Temperature Sensor:** `skin_temperature`

### Bluetooth LE (Web Bluetooth) Connection
On the **Exoskeleton Device** page (`/devices`), users on Chrome or Edge (`http://127.0.0.1:5000`, `localhost`, or HTTPS) can pair directly with an ESP32 advertising BLE via the Web Bluetooth API:
- **Advertised Device Name Prefix:** `EXO`, `CALLETON`, `ESP32`, or `MOBILITY` (with an optional scan-all toggle)
- **Custom Telemetry Service UUID:** `6e400001-b5a3-f393-e0a9-e50e24dcca9e`
- **TX Notify Characteristic UUID:** `6e400003-b5a3-f393-e0a9-e50e24dcca9e` (monitoring-only notifications; no motor-write characteristics)
- **Standard BLE Services Supported:** Battery Service (`0x180F`) and Heart Rate Service (`0x180D`)
- **Backend Endpoints:** `POST /api/device/bluetooth/status` and `POST /api/device/bluetooth/telemetry`
