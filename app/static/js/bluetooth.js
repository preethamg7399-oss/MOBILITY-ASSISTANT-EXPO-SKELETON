document.addEventListener("DOMContentLoaded", () => {
  const connectBtn = document.getElementById("bleConnectBtn");
  const disconnectBtn = document.getElementById("bleDisconnectBtn");
  const supportBadge = document.getElementById("bleSupportStatus");
  const connBadge = document.getElementById("bleConnStateBadge");
  const deviceLabel = document.getElementById("blePairedDeviceLabel");
  const statusMsg = document.getElementById("bleStatusMessage");
  const rootEl = document.getElementById("exoskeletonDeviceRoot");

  if (!rootEl) return;

  const patientId = parseInt(rootEl.getAttribute("data-patient-id"), 10) || null;
  const EXO_SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e";
  const EXO_NOTIFY_CHAR_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e";

  let activeBleDevice = null;
  let activeGattServer = null;

  const setStatusMessage = (msg) => {
    if (statusMsg) statusMsg.textContent = msg;
  };

  const setConnectedUI = (connected, labelText) => {
    if (disconnectBtn) disconnectBtn.disabled = !connected;
    if (connBadge) {
      connBadge.className = "badge px-3 py-2 " + (connected ? "badge-live" : "bg-secondary");
      connBadge.textContent = connected ? "Bluetooth Connected" : "Not Connected";
    }
    if (deviceLabel) {
      deviceLabel.textContent = labelText || "No device paired";
    }
  };

  const postJson = async (url, body) => {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Request failed");
    return data;
  };

  const updateLiveValuesUI = (readings) => {
    if (!Array.isArray(readings)) return;
    readings.forEach((r) => {
      const valEl = document.querySelector(`[data-live-reading="${r.reading_type}"]`);
      if (valEl) {
        const suffix = r.reading_type.includes("angle") || r.reading_type.includes("pitch") || r.reading_type.includes("roll") ? "°" : ` ${r.unit}`;
        valEl.textContent = `${r.value}${suffix}`;
      }
      if (r.reading_type === "battery_percentage") {
        const batEl = document.getElementById("deviceBatteryPctText");
        if (batEl) batEl.textContent = `${Number(r.value).toFixed(1)}%`;
      }
    });
  };

  if (supportBadge) {
    if (navigator.bluetooth) {
      supportBadge.className = "badge bg-success bg-opacity-10 text-success border border-success";
      supportBadge.textContent = "Bluetooth Ready";
    } else {
      supportBadge.className = "badge bg-warning bg-opacity-10 text-warning border border-warning";
      supportBadge.textContent = "Use Chrome or Edge for Bluetooth";
    }
  }

  if (connectBtn) {
    connectBtn.addEventListener("click", async () => {
      if (!navigator.bluetooth) {
        setStatusMessage("Bluetooth pairing requires Google Chrome or Microsoft Edge.");
        return;
      }
      try {
        setStatusMessage("Scanning for nearby exoskeleton Bluetooth devices...");
        activeBleDevice = await navigator.bluetooth.requestDevice({
          acceptAllDevices: true,
          optionalServices: [EXO_SERVICE_UUID, "battery_service", "heart_rate"],
        });

        const bleName = activeBleDevice.name || "Exoskeleton ESP32";
        const bleId = activeBleDevice.id || "ble-device";

        activeBleDevice.addEventListener("gattserverdisconnected", async () => {
          setConnectedUI(false, "Disconnected");
          setStatusMessage(`Disconnected from ${bleName}.`);
          try {
            await postJson("/api/device/bluetooth/status", {
              action: "disconnect",
              patient_id: patientId,
              bluetooth_device_name: bleName,
              bluetooth_device_id: bleId,
            });
          } catch (_) {}
        });

        setStatusMessage(`Connecting to ${bleName}...`);
        activeGattServer = await activeBleDevice.gatt.connect();

        await postJson("/api/device/bluetooth/status", {
          action: "connect",
          patient_id: patientId,
          bluetooth_device_name: bleName,
          bluetooth_device_id: bleId,
          is_simulated: false,
        });
        setConnectedUI(true, bleName);
        setStatusMessage(`Connected to ${bleName} (monitoring only).`);

        const collected = [];

        try {
          const batSvc = await activeGattServer.getPrimaryService("battery_service");
          const batChar = await batSvc.getCharacteristic("battery_level");
          const batVal = await batChar.readValue();
          collected.push({ reading_type: "battery_percentage", value: batVal.getUint8(0), unit: "%" });
        } catch (_) {}

        try {
          const exoSvc = await activeGattServer.getPrimaryService(EXO_SERVICE_UUID);
          const notifyChar = await exoSvc.getCharacteristic(EXO_NOTIFY_CHAR_UUID);
          await notifyChar.startNotifications();
          notifyChar.addEventListener("characteristicvaluechanged", async (event) => {
            try {
              const rawText = new TextDecoder("utf-8").decode(event.target.value).trim();
              const parsed = JSON.parse(rawText);
              const readings = Array.isArray(parsed.readings) ? parsed.readings : [parsed];
              const res = await postJson("/api/device/bluetooth/telemetry", {
                patient_id: patientId,
                bluetooth_device_name: bleName,
                is_simulated: false,
                readings,
              });
              updateLiveValuesUI(res.readings);
            } catch (_) {}
          });
        } catch (_) {}

        try {
          const hrSvc = await activeGattServer.getPrimaryService("heart_rate");
          const hrChar = await hrSvc.getCharacteristic("heart_rate_measurement");
          await hrChar.startNotifications();
          hrChar.addEventListener("characteristicvaluechanged", async (event) => {
            const val = event.target.value;
            const flags = val.getUint8(0);
            const bpm = (flags & 0x01) === 0 ? val.getUint8(1) : val.getUint16(1, true);
            const res = await postJson("/api/device/bluetooth/telemetry", {
              patient_id: patientId,
              bluetooth_device_name: bleName,
              is_simulated: false,
              readings: [{ reading_type: "ppg_heart_rate", value: bpm, unit: "BPM" }],
            });
            updateLiveValuesUI(res.readings);
          });
        } catch (_) {}

        if (collected.length > 0) {
          const res = await postJson("/api/device/bluetooth/telemetry", {
            patient_id: patientId,
            bluetooth_device_name: bleName,
            is_simulated: false,
            readings: collected,
          });
          updateLiveValuesUI(res.readings);
        }
      } catch (err) {
        setStatusMessage(`Connection cancelled or failed: ${err.message}`);
      }
    });
  }

  if (disconnectBtn) {
    disconnectBtn.addEventListener("click", async () => {
      try {
        if (activeGattServer && activeGattServer.connected) {
          activeGattServer.disconnect();
        }
        await postJson("/api/device/bluetooth/status", {
          action: "disconnect",
          patient_id: patientId,
        });
        setConnectedUI(false, "No device paired");
        setStatusMessage("Bluetooth disconnected.");
      } catch (err) {
        setStatusMessage(`Disconnect error: ${err.message}`);
      }
    });
  }
});
