from app.models import Device


def test_esp32_authentication_and_telemetry_ingestion(client, app, sample_users):
    # Unauthenticated request rejected
    res = client.post("/api/esp32/telemetry", json={
        "device_id": sample_users["device_uid"],
        "patient_id": sample_users["p1_id"],
        "reading_type": "knee_angle",
        "value": 42,
        "unit": "degrees",
    })
    assert res.status_code == 401

    # Wrong key rejected
    res = client.post(
        "/api/esp32/telemetry",
        headers={"X-Device-ID": sample_users["device_uid"], "X-Device-Key": "wrong-key"},
        json={"reading_type": "knee_angle", "value": 42, "unit": "degrees"},
    )
    assert res.status_code == 401

    # Mismatched patient_id rejected (cannot write to patient 2)
    res = client.post(
        "/api/esp32/telemetry",
        headers={"X-Device-ID": sample_users["device_uid"], "X-Device-Key": sample_users["device_key"]},
        json={
            "patient_id": sample_users["p2_id"],
            "reading_type": "knee_angle",
            "value": 42,
            "unit": "degrees",
        },
    )
    assert res.status_code == 403

    # Out-of-bounds angle rejected
    res = client.post(
        "/api/esp32/telemetry",
        headers={"X-Device-ID": sample_users["device_uid"], "X-Device-Key": sample_users["device_key"]},
        json={
            "patient_id": sample_users["p1_id"],
            "reading_type": "left_knee_angle",
            "value": 240,
            "unit": "degrees",
        },
    )
    assert res.status_code == 400

    # Valid ESP32 batch ingestion succeeds and marks device online
    res = client.post(
        "/api/esp32/telemetry",
        headers={"X-Device-ID": sample_users["device_uid"], "X-Device-Key": sample_users["device_key"]},
        json={
            "readings": [
                {"reading_type": "left_knee_angle", "value": 42, "unit": "degrees", "recorded_at": "2026-12-01T11:30:00"},
                {"reading_type": "battery_percentage", "value": 81.5, "unit": "%"},
            ]
        },
    )
    assert res.status_code == 201
    assert res.get_json()["count"] == 2

    with app.app_context():
        dev = Device.query.filter_by(device_uid=sample_users["device_uid"]).first()
        assert dev.connection_status == "online"
        assert dev.connection_type == "wifi"
        assert dev.is_simulated_mode is False
        assert dev.battery_percentage == 81.5


def test_bluetooth_connection_and_telemetry(client, app, sample_users):
    client.post("/api/login", json={"email": "p1@example.com", "password": "StrongPass1!"})

    # Connect via Bluetooth
    res = client.post("/api/device/bluetooth/status", json={
        "action": "connect",
        "bluetooth_device_name": "ESP32-CALLETON-01",
        "bluetooth_device_id": "AA:BB:CC:11:22:33",
        "is_simulated": False,
    })
    assert res.status_code == 200
    dev_json = res.get_json()["device"]
    assert dev_json["connection_type"] == "bluetooth"
    assert dev_json["connection_status"] == "online"
    assert dev_json["bluetooth_device_name"] == "ESP32-CALLETON-01"

    # Stream BLE telemetry readings
    res = client.post("/api/device/bluetooth/telemetry", json={
        "bluetooth_device_name": "ESP32-CALLETON-01",
        "is_simulated": False,
        "readings": [
            {"reading_type": "left_knee_angle", "value": 36.5, "unit": "degrees"},
            {"reading_type": "battery_percentage", "value": 79.0, "unit": "%"},
        ],
    })
    assert res.status_code == 201
    assert len(res.get_json()["readings"]) == 2
    assert res.get_json()["device"]["battery_percentage"] == 79.0

    # Patient isolation: cannot update another patient's Bluetooth status
    res = client.post("/api/device/bluetooth/status", json={
        "action": "connect",
        "patient_id": sample_users["p2_id"],
    })
    assert res.status_code == 403

    # Disconnect
    res = client.post("/api/device/bluetooth/status", json={"action": "disconnect"})
    assert res.status_code == 200
    assert res.get_json()["device"]["connection_status"] == "offline"
