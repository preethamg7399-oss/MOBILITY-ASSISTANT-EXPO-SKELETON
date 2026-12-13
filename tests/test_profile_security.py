"""Tests for Account Security & Login Settings on /profile."""
from app.extensions import db
from app.models import User, Patient, AccessLog


def test_profile_security_email_and_password_flow(client, sample_users):
    # Sign in as Patient 1
    login = client.post(
        "/api/login",
        json={"email": "p1@example.com", "password": "StrongPass1!"},
    )
    assert login.status_code == 200
    p1_id = sample_users["p1_id"]
    p1_user_id = sample_users["p1_user_id"]

    # GET /profile renders new Account Security & Login Settings section cleanly
    pg = client.get("/profile")
    assert pg.status_code == 200
    assert b"Account Security" in pg.data
    assert b"Change Username / Email" in pg.data
    assert b"Change Password" in pg.data
    assert b"data-toggle-password" in pg.data

    # 5a. Reject incorrect current password when changing email
    bad_email_pw = client.post(
        "/profile",
        data={
            "security_action": "change_email",
            "email-new_email": "p1.updated@example.com",
            "email-current_password": "WrongPassword99!",
        },
        follow_redirects=True,
    )
    assert bad_email_pw.status_code == 400
    assert b"Current password is incorrect" in bad_email_pw.data

    # 6. Reject duplicate email already belonging to p2@example.com
    dup_email = client.post(
        "/profile",
        data={
            "security_action": "change_email",
            "email-new_email": "p2@example.com",
            "email-current_password": "StrongPass1!",
        },
        follow_redirects=True,
    )
    assert dup_email.status_code == 400
    assert b"already registered" in dup_email.data

    # 1. Change email successfully
    ok_email = client.post(
        "/profile",
        data={
            "security_action": "change_email",
            "email-new_email": "p1.updated@example.com",
            "email-current_password": "StrongPass1!",
        },
        follow_redirects=True,
    )
    assert ok_email.status_code == 200
    assert b"Login email updated to p1.updated@example.com" in ok_email.data

    # Verify patient clinical record and role are untouched
    with client.application.app_context():
        u = db.session.get(User, p1_user_id)
        p = db.session.get(Patient, p1_id)
        assert u.email == "p1.updated@example.com"
        assert u.role == "patient"
        assert p.blood_group == "A+"

    # 2. Log out and log in using the NEW email (and confirm old email fails)
    client.post("/api/logout")
    old_login = client.post("/api/login", json={"email": "p1@example.com", "password": "StrongPass1!"})
    assert old_login.status_code == 401
    new_email_login = client.post("/api/login", json={"email": "p1.updated@example.com", "password": "StrongPass1!"})
    assert new_email_login.status_code == 200

    # 5b. Reject incorrect current password on password change
    bad_cur_pw = client.post(
        "/profile",
        data={
            "security_action": "change_password",
            "pw-current_password": "NotThePassword1!",
            "pw-new_password": "N3wStr0ng!Pass#99",
            "pw-confirm_new_password": "N3wStr0ng!Pass#99",
        },
        follow_redirects=True,
    )
    assert bad_cur_pw.status_code == 400
    assert b"Current password is incorrect" in bad_cur_pw.data

    # 7. Reject mismatched new passwords
    mismatch_pw = client.post(
        "/profile",
        data={
            "security_action": "change_password",
            "pw-current_password": "StrongPass1!",
            "pw-new_password": "N3wStr0ng!Pass#99",
            "pw-confirm_new_password": "Different!Pass#99",
        },
        follow_redirects=True,
    )
    assert mismatch_pw.status_code == 400
    assert b"must match" in mismatch_pw.data

    # Reject weak password
    weak_pw = client.post(
        "/profile",
        data={
            "security_action": "change_password",
            "pw-current_password": "StrongPass1!",
            "pw-new_password": "weakpassword",
            "pw-confirm_new_password": "weakpassword",
        },
        follow_redirects=True,
    )
    assert weak_pw.status_code == 400
    assert b"uppercase" in weak_pw.data

    # 3. Change password successfully
    ok_pw = client.post(
        "/profile",
        data={
            "security_action": "change_password",
            "pw-current_password": "StrongPass1!",
            "pw-new_password": "N3wStr0ng!Pass#99",
            "pw-confirm_new_password": "N3wStr0ng!Pass#99",
        },
        follow_redirects=True,
    )
    assert ok_pw.status_code == 200
    assert b"Password updated securely" in ok_pw.data

    # Confirm hashed password (not plain-text) & no password leaked into AccessLog
    with client.application.app_context():
        u = db.session.get(User, p1_user_id)
        assert u.password_hash != "N3wStr0ng!Pass#99"
        assert u.check_password("N3wStr0ng!Pass#99")
        logs = AccessLog.query.filter_by(user_id=p1_user_id).all()
        assert all("N3wStr0ng" not in (l.details or "") and "StrongPass1!" not in (l.details or "") for l in logs)

    # 4. Log out and log in with NEW password (and confirm old password fails)
    client.post("/api/logout")
    old_pw_login = client.post("/api/login", json={"email": "p1.updated@example.com", "password": "StrongPass1!"})
    assert old_pw_login.status_code == 401
    new_pw_login = client.post("/api/login", json={"email": "p1.updated@example.com", "password": "N3wStr0ng!Pass#99"})
    assert new_pw_login.status_code == 200

