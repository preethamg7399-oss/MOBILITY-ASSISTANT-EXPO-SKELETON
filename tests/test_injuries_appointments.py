def test_injuries_appointments_and_notifications_apis(client, sample_users):
    client.post("/api/login", json={"email": "p1@example.com", "password": "StrongPass1!"})

    # Injury record
    res = client.post("/api/injury-records", json={
        "title": "Right Ankle Sprain",
        "injury_date": "2026-11-15",
        "description": "Mild sprain during outdoor walk.",
        "treatment_info": "Rest and compression.",
    })
    assert res.status_code == 201
    res = client.get("/api/injury-records")
    assert res.status_code == 200
    assert len(res.get_json()["records"]) == 1

    # Appointment
    res = client.post("/api/appointments", json={
        "doctor_name": "Ananya Gupta",
        "appointment_date": "2026-12-10",
        "appointment_time": "11:00",
        "hospital_or_clinic": "Calleton Mobility Clinic",
    })
    assert res.status_code == 201
    res = client.get("/api/appointments")
    assert res.status_code == 200
    assert len(res.get_json()["appointments"]) == 1

    # Notification create & mark read
    res = client.post("/api/notifications", json={
        "title": "Follow-up Reminder",
        "description": "Bring gait log to appointment.",
        "category": "appointment",
        "severity": "info",
    })
    assert res.status_code == 201
    nid = res.get_json()["notification"]["id"]
    res = client.put(f"/api/notifications/{nid}/read")
    assert res.status_code == 200
    assert res.get_json()["notification"]["is_read"] is True
