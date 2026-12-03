from app.services.activity_service import rule_based_activity_classifier
from app.models import Notification


def test_activity_logging_and_fall_notification(client, app, sample_users):
    client.post("/api/login", json={"email": "p1@example.com", "password": "StrongPass1!"})

    res = client.post("/api/activity-records", json={
        "activity_type": "walking",
        "duration_minutes": 20,
        "steps": 1400,
        "estimated_distance_m": 1000,
        "estimated_calories": 64,
        "source": "manual",
    })
    assert res.status_code == 201
    assert res.get_json()["record"]["is_experimental"] is False

    # Possible fall generates critical activity notification
    res = client.post("/api/activity-records", json={
        "activity_type": "possible_fall",
        "duration_minutes": 1,
        "source": "simulated",
    })
    assert res.status_code == 201

    with app.app_context():
        fall_notif = Notification.query.filter_by(
            patient_id=sample_users["p1_id"],
            category="activity",
            severity="critical",
        ).first()
        assert fall_notif is not None


def test_rule_based_classifier_flags_experimental():
    res_walk = rule_based_activity_classifier(hip_angle_deg=22, knee_angle_deg=35, imu_accel_mag=11.0, foot_pressure_kpa=30)
    assert res_walk["predicted_activity"] == "walking"
    assert res_walk["is_experimental"] is False

    res_run = rule_based_activity_classifier(hip_angle_deg=30, knee_angle_deg=55, imu_accel_mag=16.5, foot_pressure_kpa=55)
    assert res_run["predicted_activity"] == "running"
    assert res_run["is_experimental"] is True


def test_device_dashboard_has_no_motor_activation_and_has_bluetooth(client, sample_users):
    client.post("/api/login", json={"email": "p1@example.com", "password": "StrongPass1!"})
    res = client.get("/devices")
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert "Monitoring Only" in html
    assert "18-Sensor Prototype Architecture" not in html
    assert "Joint Angles &amp; Waist Orientation" in html
    assert "Connect via Bluetooth" in html
    assert "bluetooth.js" in html
