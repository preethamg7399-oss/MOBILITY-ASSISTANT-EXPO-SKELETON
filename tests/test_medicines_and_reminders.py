from app.models import MedicineSchedule


def test_medicine_creation_and_schedule_status_update(client, app, sample_users):
    client.post("/api/login", json={"email": "p1@example.com", "password": "StrongPass1!"})

    res = client.post("/api/medicines", json={
        "name": "Calcium Citrate",
        "dosage": "500 mg",
        "frequency": "Once daily",
        "scheduled_time": "09:00",
        "food_instructions": "After breakfast",
    })
    assert res.status_code == 201

    res = client.get("/api/medicines")
    assert res.status_code == 200
    data = res.get_json()
    assert len(data["medicines"]) == 1
    assert len(data["today_schedules"]) >= 1

    sched_id = data["today_schedules"][0]["id"]
    res = client.put(f"/api/medicine-schedule/{sched_id}/status", json={"status": "taken"})
    assert res.status_code == 200
    updated = res.get_json()["schedule"]
    assert updated["status"] == "taken"
    assert updated["taken_at"] is not None

    with app.app_context():
        sched = MedicineSchedule.query.get(sched_id)
        assert sched.status == "taken"
        assert sched.taken_at is not None

    # Reminder check endpoint works
    res = client.get("/api/reminders/check")
    assert res.status_code == 200
    assert "due_reminders" in res.get_json()
