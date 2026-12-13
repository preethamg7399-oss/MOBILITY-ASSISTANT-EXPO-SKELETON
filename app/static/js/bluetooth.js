/**
 * CALLETON ESP32 Web Bluetooth LE Controller (Offline-Capable + WINS Queue Fallback)
 */
document.addEventListener("DOMContentLoaded", () => {
  const connectBtn = document.getElementById("bleConnectBtn");
  const disconnectBtn = document.getElementById("bleDisconnectBtn");
  const supportBadge = document.getElementById("bleSupportStatus");
  const sourceBadge = document.getElementById("bleSourceBadge");
  const connBadge = document.getElementById("bleConnStateBadge");
  const deviceLabel = document.getElementById("blePairedDeviceLabel");
  const lastConnLabel = document.getElementById("bleLastConnectedAt");
  const offlineBufLabel = document.getElementById("bleOfflineBufferCount");
  const statusMsg = document.getElementById("bleStatusMessage");
  const rootEl = document.getElementById("exoskeletonDeviceRoot");

  if (!rootEl) return;

  const patientId = parseInt(rootEl.getAttribute("data-patient-id"), 10) || null;
  const deviceUid = rootEl.getAttribute("data-device-uid") || "EXO-001";
  const deviceCode = rootEl.getAttribute("data-device-code") || "CAL-DEV-2001";

  let activeBleDevice = null;
  let activeGattServer = null;
  let manualDisconnect = false;
  let reconnectTimer = null;
  let reconnectAttempts = 0;
  let offlineBufferedCount = 0;

  const getUuidConfig = () => ({
    serviceUuid: (document.getElementById("bleServiceUuidInput")?.value || "6e400001-b5a3-f393-e0a9-e50e24dcca9e").trim().toLowerCase(),
    notifyCharUuid: (document.getElementById("bleCharUuidInput")?.value || "6e400003-b5a3-f393-e0a9-e50e24dcca9e").trim().toLowerCase(),
  });

  const setStatusMessage = (msg, isError = false) => {
    if (statusMsg) {
      statusMsg.textContent = msg;
      statusMsg.className = `small mt-2 ${isError ? "text-danger" : "text-info"}`;
    }
  };

  const setConnectedUI = (connected, labelText, isRealHardware = true) => {
    if (disconnectBtn) disconnectBtn.disabled = !connected;
    if (connBadge) {
      connBadge.className = "badge px-3 py-2 " + (connected ? "badge-live" : "bg-secondary");
      connBadge.textContent = connected ? "Bluetooth Connected" : "Bluetooth Disconnected";
    }
    if (sourceBadge) {
      sourceBadge.className = "badge " + (connected && isRealHardware ? "badge-live" : "badge-sim");
      sourceBadge.textContent = connected && isRealHardware ? "Real Hardware BLE" : "Simulated / Idle";
    }
    if (deviceLabel && labelText !== undefined) {
      deviceLabel.textContent = labelText || "No device paired";
    }
    if (connected && lastConnLabel) {
      lastConnLabel.textContent = new Date().toLocaleString();
    }
    if (window.CalletonOfflineDB) {
      window.CalletonOfflineDB.putOne(window.CalletonOfflineDB.STORES.META, {
        key: "ble_status",
        value: {
          connected,
          device_uid: deviceUid,
          device_code: deviceCode,
          name: labelText || null,
          isRealHardware: Boolean(connected && isRealHardware),
          lastConnectedAt: connected ? new Date().toISOString() : null,
        },
      }).catch(() => {});
    }
  };

  const postJson = async (url, body) => {
    if (window.CalletonOfflineSync && !window.CalletonOfflineSync.isServerReachable()) {
      throw new Error("OFFLINE");
    }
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
        const suffix = r.reading_type.includes("angle") || r.reading_type.includes("pitch") || r.reading_type.includes("roll") ? "°" : ` ${r.unit || ""}`;
        valEl.textContent = `${r.value}${suffix}`;
      }
      if (r.reading_type === "battery_percentage") {
        const batEl = document.getElementById("deviceBatteryPctText");
        if (batEl) batEl.textContent = `${Number(r.value).toFixed(1)}%`;
      }
    });
  };

  async function ingestBleReadings(bleName, readings) {
    updateLiveValuesUI(readings);
    try {
      const res = await postJson("/api/device/bluetooth/telemetry", {
        patient_id: patientId,
        device_uid: deviceUid,
        bluetooth_device_name: bleName,
        is_simulated: false,
        readings,
      });
      if (res && res.readings) updateLiveValuesUI(res.readings);
    } catch (_) {
      // Server/Internet offline -> store real BLE telemetry locally in IndexedDB for WINS sync
      if (window.CalletonOfflineDB) {
        for (const r of readings) {
          const isAlert = r.reading_type === "battery_percentage" && Number(r.value) < 20;
          await window.CalletonOfflineDB.enqueueRecord({
            priority: isAlert ? "P1" : "P2",
            record_type: "device_telemetry",
            patient_id: patientId,
            device_uid: deviceUid,
            is_synthetic: false,
            payload: {
              bluetooth_device_name: bleName,
              battery_percentage: r.reading_type === "battery_percentage" ? Number(r.value) : undefined,
              reading_type: r.reading_type,
              value: r.value,
              unit: r.unit,
              fault_status: isAlert ? "Low Battery BLE Offline" : "Normal",
            },
          });
          offlineBufferedCount += 1;
        }
        if (offlineBufLabel) {
          offlineBufLabel.textContent = `${offlineBufferedCount} buffered locally`;
          offlineBufLabel.className = "badge bg-warning text-dark";
        }
        if (window.CalletonOfflineSync) await window.CalletonOfflineSync.updateGlobalBadges();
      }
    }
  }

  async function connectToGattDevice(bleDevice) {
    const bleName = bleDevice.name || `ESP32-${deviceUid}`;
    const bleId = bleDevice.id || "ble-device";
    const { serviceUuid, notifyCharUuid } = getUuidConfig();

    setStatusMessage(`Connecting GATT to ${bleName} (${deviceCode})...`);
    activeGattServer = await bleDevice.gatt.connect();
    reconnectAttempts = 0;

    try {
      await postJson("/api/device/bluetooth/status", {
        action: "connect",
        patient_id: patientId,
        device_uid: deviceUid,
        bluetooth_device_name: bleName,
        bluetooth_device_id: bleId,
        is_simulated: false,
      });
    } catch (_) {
      setStatusMessage(`Connected to ${bleName} in OFFLINE mode — readings will queue locally in WINS.`);
    }

    setConnectedUI(true, bleName, true);
    if (!statusMsg.textContent.includes("OFFLINE")) {
      setStatusMessage(`Connected to ${bleName} (${deviceCode}) — Monitoring Only.`);
    }

    const collected = [];
    try {
      const batSvc = await activeGattServer.getPrimaryService("battery_service");
      const batChar = await batSvc.getCharacteristic("battery_level");
      const batVal = await batChar.readValue();
      collected.push({ reading_type: "battery_percentage", value: batVal.getUint8(0), unit: "%" });
    } catch (_) {}

    try {
      const exoSvc = await activeGattServer.getPrimaryService(serviceUuid);
      const notifyChar = await exoSvc.getCharacteristic(notifyCharUuid);
      await notifyChar.startNotifications();
      notifyChar.addEventListener("characteristicvaluechanged", async (event) => {
        try {
          const rawText = new TextDecoder("utf-8").decode(event.target.value).trim();
          const parsed = JSON.parse(rawText);
          const readings = Array.isArray(parsed.readings) ? parsed.readings : [parsed];
          await ingestBleReadings(bleName, readings);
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
        await ingestBleReadings(bleName, [{ reading_type: "ppg_heart_rate", value: bpm, unit: "BPM" }]);
      });
    } catch (_) {}

    if (collected.length > 0) {
      await ingestBleReadings(bleName, collected);
    }
  }

  if (supportBadge) {
    if (navigator.bluetooth) {
      supportBadge.className = "badge bg-success bg-opacity-10 text-success border border-success";
      supportBadge.textContent = "Web Bluetooth Ready";
    } else if (!window.isSecureContext) {
      supportBadge.className = "badge bg-danger bg-opacity-10 text-danger border border-danger";
      supportBadge.textContent = "HTTPS / localhost Required";
    } else {
      supportBadge.className = "badge bg-warning bg-opacity-10 text-warning border border-warning";
      supportBadge.textContent = "Use Chrome or Edge for BLE";
    }
  }

  if (connectBtn) {
    connectBtn.addEventListener("click", async () => {
      if (!navigator.bluetooth) {
        setStatusMessage("Web Bluetooth unavailable: open over HTTPS or localhost in Google Chrome / Microsoft Edge.", true);
        return;
      }
      manualDisconnect = false;
      const { serviceUuid } = getUuidConfig();
      try {
        setStatusMessage(`Scanning nearby BLE devices for ${deviceCode} (Service ${serviceUuid.slice(0, 8)}...)...`);
        activeBleDevice = await navigator.bluetooth.requestDevice({
          acceptAllDevices: true,
          optionalServices: [serviceUuid, "battery_service", "heart_rate"],
        });

        activeBleDevice.addEventListener("gattserverdisconnected", async () => {
          setConnectedUI(false, "Disconnected", false);
          try {
            await postJson("/api/device/bluetooth/status", {
              action: "disconnect",
              patient_id: patientId,
              device_uid: deviceUid,
              bluetooth_device_name: activeBleDevice.name || deviceUid,
              bluetooth_device_id: activeBleDevice.id || "ble-device",
            });
          } catch (_) {}

          const autoRe = document.getElementById("bleAutoReconnectChk")?.checked;
          if (!manualDisconnect && autoRe && reconnectAttempts < 3) {
            reconnectAttempts += 1;
            setStatusMessage(`BLE disconnected unexpectedly. Auto-reconnecting (attempt ${reconnectAttempts}/3)...`, true);
            reconnectTimer = setTimeout(async () => {
              try {
                await connectToGattDevice(activeBleDevice);
              } catch (_) {}
            }, 2500);
          } else {
            setStatusMessage(`Disconnected from ${activeBleDevice.name || deviceUid}.`);
          }
        });

        await connectToGattDevice(activeBleDevice);
      } catch (err) {
        setStatusMessage(`Bluetooth connection error: ${err.message}`, true);
      }
    });
  }

  if (disconnectBtn) {
    disconnectBtn.addEventListener("click", async () => {
      manualDisconnect = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      try {
        if (activeGattServer && activeGattServer.connected) {
          activeGattServer.disconnect();
        }
        try {
          await postJson("/api/device/bluetooth/status", {
            action: "disconnect",
            patient_id: patientId,
            device_uid: deviceUid,
          });
        } catch (_) {}
        setConnectedUI(false, "No device paired", false);
        setStatusMessage("Bluetooth disconnected cleanly.");
      } catch (err) {
        setStatusMessage(`Disconnect error: ${err.message}`, true);
      }
    });
  }
});
