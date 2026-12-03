from app.models import Notification


def test_health_entry_and_threshold_alert(client, app, sample_users):
    client.post("/api/login", json={"email": "p1@example.com", "password": "StrongPass1!"})

    # Normal BP entry
    res = client.post("/api/health-records", json={
        "parameter_type": "blood_pressure",
        "value_primary": 120,
        "value_secondary": 80,
        "unit": "mmHg",
        "source": "manual",
    })
    assert res.status_code == 201
    assert res.get_json()["alerts_triggered"] == 0

    # High HR exceeding default threshold (110 BPM) -> triggers alert for patient + caregiver
    res = client.post("/api/health-records", json={
        "parameter_type": "heart_rate",
        "value_primary": 135,
        "unit": "BPM",
        "source": "manual",
    })
    assert res.status_code == 201
    assert res.get_json()["alerts_triggered"] >= 1

    # Irregular heartbeat symptom report
    res = client.post("/api/health-records", json={
        "parameter_type": "irregular_heartbeat",
        "symptoms": "Palpitations, Dizziness",
        "notes": "Felt briefly while standing",
    })
    assert res.status_code == 201

    with app.app_context():
        notifs = Notification.query.filter_by(patient_id=sample_users["p1_id"], category="health").all()
        assert len(notifs) >= 2
