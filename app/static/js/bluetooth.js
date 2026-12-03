document.addEventListener("DOMContentLoaded", () => {
  const connectBtn = document.getElementById("bleConnectBtn");
  const disconnectBtn = document.getElementById("bleDisconnectBtn");
  const simConnectBtn = document.getElementById("bleSimConnectBtn");
  const scanAllCheck = document.getElementById("bleScanAllCheck");
  const supportBadge = document.getElementById("bleSupportStatus");
  const connBadge = document.getElementById("bleConnStateBadge");
  const deviceLabel = document.getElementById("blePairedDeviceLabel");
  const logBox = document.getElementById("bleEventLog");
  const rootEl = document.getElementById("exoskeletonDeviceRoot");

  if (!rootEl) return;

  const patientId = parseInt(rootEl.getAttribute("data-patient-id"), 10) || null;
  const EXO_SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e";
  const EXO_NOTIFY_CHAR_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e";

  let activeBleDevice = null;
  let activeGattServer = null;
  let simActive = false;

  const appendLog = (msg) => {
    if (!logBox) return;
    const ts = new Date().toLocaleTimeString();
    const line = document.createElement("div");
    line.textContent = `[${ts}] ${msg}`;
    logBox.prepend(line);
    while (logBox.children.length > 15) {
      logBox.removeChild(logBox.lastChild);
    }
  };

  const setConnectedUI = (connected, labelText, isSimulated = false) => {
    if (disconnectBtn) disconnectBtn.disabled = !connected;
    if (connBadge) {
      connBadge.className = "badge px-3 py-2 " + (connected ? (isSimulated ? "badge-sim" : "badge-live") : "bg-secondary");
      connBadge.textContent = connected
        ? isSimulated
          ? "Bluetooth Connected (Simulated Demo)"
          : "Bluetooth LE Connected (Live)"
        : "Bluetooth Disconnected";
    }
    if (deviceLabel) {
      deviceLabel.textContent = labelText || "Not Paired";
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

  // Browser Web Bluetooth support indicator
  if (supportBadge) {
    if (navigator.bluetooth) {
      supportBadge.className = "badge bg-success bg-opacity-10 text-success border border-success";
      supportBadge.textContent = "Web Bluetooth Ready (Chrome / Edge)";
    } else {
      supportBadge.className = "badge bg-warning bg-opacity-10 text-warning border border-warning";
      supportBadge.textContent = "Web Bluetooth Unavailable in This Browser (Use Chrome/Edge on localhost or HTTPS)";
    }
  }

  // Real Web Bluetooth Connect
  if (connectBtn) {
    connectBtn.addEventListener("click", async () => {
      if (!navigator.bluetooth) {
        appendLog("Web Bluetooth API is not supported in this browser. Open http://127.0.0.1:5000 in Chrome or Edge.");
        return;
      }
      try {
        appendLog("Scanning for ESP32 Exoskeleton BLE device...");
        const scanAll = scanAllCheck && scanAllCheck.checked;
        const options = scanAll
          ? {
              acceptAllDevices: true,
              optionalServices: [EXO_SERVICE_UUID, "battery_service", "heart_rate"],
            }
          : {
              filters: [
                { namePrefix: "EXO" },
                { namePrefix: "CALLETON" },
                { namePrefix: "ESP32" },
                { namePrefix: "MOBILITY" },
              ],
              optionalServices: [EXO_SERVICE_UUID, "battery_service", "heart_rate"],
            };

        activeBleDevice = await navigator.bluetooth.requestDevice(options);
        const bleName = activeBleDevice.name || "ESP32-BLE-Device";
        const bleId = activeBleDevice.id || "ble-device";

        activeBleDevice.addEventListener("gattserverdisconnected", async () => {
          appendLog(`Bluetooth device disconnected: ${bleName}`);
          setConnectedUI(false, "Disconnected");
          try {
            await postJson("/api/device/bluetooth/status", {
              action: "disconnect",
              patient_id: patientId,
              bluetooth_device_name: bleName,
              bluetooth_device_id: bleId,
            });
          } catch (_) {}
        });

        appendLog(`Connecting GATT server on ${bleName}...`);
        activeGattServer = await activeBleDevice.gatt.connect();
        simActive = false;

        await postJson("/api/device/bluetooth/status", {
          action: "connect",
          patient_id: patientId,
          bluetooth_device_name: bleName,
          bluetooth_device_id: bleId,
          is_simulated: false,
        });
        setConnectedUI(true, `${bleName} (${bleId})`, false);
        appendLog(`Connected via Bluetooth LE to ${bleName}. Monitoring-only mode active.`);

        const collected = [];

        // 1. Optional Battery Service (0x180F)
        try {
          const batSvc = await activeGattServer.getPrimaryService("battery_service");
          const batChar = await batSvc.getCharacteristic("battery_level");
          const batVal = await batChar.readValue();
          const pct = batVal.getUint8(0);
          collected.push({ reading_type: "battery_percentage", value: pct, unit: "%" });
          appendLog(`Read BLE Battery Level: ${pct}%`);
        } catch (_) {}

        // 2. Optional Custom ESP32 Telemetry Service (Notify JSON)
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
              appendLog(`Received BLE telemetry (${readings.length} reading(s))`);
            } catch (err) {
              appendLog(`BLE telemetry parse error: ${err.message}`);
            }
          });
          appendLog("Subscribed to ESP32 BLE Telemetry Notifications.");
        } catch (_) {
          appendLog("Connected to BLE device (custom telemetry UUID 6e400001... not advertised; ready for standard services).");
        }

        // 3. Optional Standard Heart Rate Service (0x180D)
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
            appendLog(`BLE PPG Heart Rate: ${bpm} BPM`);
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
        appendLog(`Bluetooth connection cancelled or failed: ${err.message}`);
      }
    });
  }

  // Simulated Bluetooth Pairing Test (Demo Mode)
  if (simConnectBtn) {
    simConnectBtn.addEventListener("click", async () => {
      try {
        const simName = "ESP32-EXO-001-BLE (Demo)";
        simActive = true;
        await postJson("/api/device/bluetooth/status", {
          action: "connect",
          patient_id: patientId,
          bluetooth_device_name: simName,
          bluetooth_device_id: "SIM-BLE-001",
          is_simulated: true,
        });
        const sampleReadings = [
          { reading_type: "left_hip_angle", value: +(15 + Math.random() * 10).toFixed(1), unit: "degrees" },
          { reading_type: "right_hip_angle", value: +(14 + Math.random() * 10).toFixed(1), unit: "degrees" },
          { reading_type: "left_knee_angle", value: +(24 + Math.random() * 16).toFixed(1), unit: "degrees" },
          { reading_type: "right_knee_angle", value: +(22 + Math.random() * 16).toFixed(1), unit: "degrees" },
          { reading_type: "waist_imu_pitch", value: +(-1.5 + Math.random() * 3).toFixed(1), unit: "degrees" },
          { reading_type: "battery_percentage", value: +(78 + Math.random() * 8).toFixed(1), unit: "%" },
          { reading_type: "ppg_heart_rate", value: Math.round(74 + Math.random() * 8), unit: "BPM" },
        ];
        const res = await postJson("/api/device/bluetooth/telemetry", {
          patient_id: patientId,
          bluetooth_device_name: simName,
          is_simulated: true,
          readings: sampleReadings,
        });
        setConnectedUI(true, `${simName} (Demo)`, true);
        updateLiveValuesUI(res.readings);
        appendLog(`Simulated Bluetooth pairing synced ${res.readings.length} sample readings.`);
      } catch (err) {
        appendLog(`Simulated Bluetooth error: ${err.message}`);
      }
    });
  }

  // Disconnect Bluetooth
  if (disconnectBtn) {
    disconnectBtn.addEventListener("click", async () => {
      try {
        if (activeGattServer && activeGattServer.connected) {
          activeGattServer.disconnect();
        }
        simActive = false;
        await postJson("/api/device/bluetooth/status", {
          action: "disconnect",
          patient_id: patientId,
        });
        setConnectedUI(false, "Disconnected");
        appendLog("Bluetooth connection closed.");
      } catch (err) {
        appendLog(`Disconnect error: ${err.message}`);
      }
    });
  }
});

