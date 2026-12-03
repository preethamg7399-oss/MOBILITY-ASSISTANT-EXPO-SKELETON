from app.models import User


def test_api_register_and_password_hashing(client, app):
    res = client.post("/api/register", json={
        "full_name": "Test Patient",
        "email": "newpatient@example.com",
        "password": "Password123!",
        "role": "patient",
        "phone_number": "1234567890",
        "emergency_contact": "Relative 0987654321",
    })
    assert res.status_code == 201
    data = res.get_json()
    assert data["patient_id"] is not None

    with app.app_context():
        user = User.query.filter_by(email="newpatient@example.com").first()
        assert user is not None
        assert user.password_hash != "Password123!"
        assert user.check_password("Password123!") is True
        assert user.check_password("WrongPass") is False


def test_login_and_patient_data_isolation(client, sample_users):
    # Log in as Patient 1
    res = client.post("/api/login", json={
        "email": "p1@example.com",
        "password": "StrongPass1!",
    })
    assert res.status_code == 200

    # Patient 1 creates a health record for self
    res = client.post("/api/health-records", json={
        "parameter_type": "heart_rate",
        "value_primary": 78,
        "unit": "BPM",
    })
    assert res.status_code == 201

    # Patient 1 tries to access Patient 2's private profile -> must be 403
    res = client.get(f"/api/patient/profile?patient_id={sample_users['p2_id']}")
    assert res.status_code == 403

    # Patient 1 tries to read Patient 2's health records -> must be 403
    res = client.get(f"/api/health-records?patient_id={sample_users['p2_id']}")
    assert res.status_code == 403

    # Patient 1 tries to write to Patient 2 -> must be 403
    res = client.post("/api/health-records", json={
        "patient_id": sample_users["p2_id"],
        "parameter_type": "heart_rate",
        "value_primary": 99,
    })
    assert res.status_code == 403


def test_caregiver_authorization_and_admin_guard(client, sample_users):
    # Caregiver logs in
    res = client.post("/api/login", json={
        "email": "cg@example.com",
        "password": "CarePass1!",
    })
    assert res.status_code == 200

    # Caregiver IS assigned to Patient 1
    res = client.get(f"/api/patient/profile?patient_id={sample_users['p1_id']}")
    assert res.status_code == 200

    # Caregiver is NOT assigned to Patient 2 -> 403
    res = client.get(f"/api/patient/profile?patient_id={sample_users['p2_id']}")
    assert res.status_code == 403

    # Caregiver cannot access Admin Console -> 403
    res = client.get("/admin")
    assert res.status_code == 403


def test_web_pages_render_for_authenticated_patient(client, sample_users):
    client.post("/api/login", json={"email": "p1@example.com", "password": "StrongPass1!"})
    for path in ("/", "/dashboard", "/health", "/activities", "/medicines", "/injuries", "/appointments", "/devices", "/notifications", "/profile"):
        res = client.get(path)
        assert res.status_code == 200, f"Expected 200 for {path}, got {res.status_code}"


def test_html_form_login_and_register(client):
    res = client.post("/register", data={
        "full_name": "Web Form Patient",
        "email": "webform@example.com",
        "password": "WebPassword123!",
        "confirm_password": "WebPassword123!",
        "phone_number": "+91-9876543210",
        "emergency_contact": "Guardian 123456",
        "role": "patient",
    }, follow_redirects=True)
    assert res.status_code == 200
    assert "Main Patient Dashboard" in res.get_data(as_text=True)

    client.get("/logout", follow_redirects=True)
    res2 = client.post("/login", data={
        "email": "webform@example.com",
        "password": "WebPassword123!",
        "remember_me": "y",
    }, follow_redirects=True)
    assert res2.status_code == 200
    assert "Main Patient Dashboard" in res2.get_data(as_text=True)
