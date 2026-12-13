document.addEventListener("DOMContentLoaded", () => {
  const feedbackEl = document.getElementById("testingFeedbackAlert");
  if (!feedbackEl) return;

  const showFeedback = (msg, type = "info") => {
    feedbackEl.className = `alert alert-${type} small py-2 mb-3`;
    feedbackEl.textContent = msg;
    feedbackEl.classList.remove("d-none");
  };

  const apiPost = async (url, body, method = "POST") => {
    const res = await fetch(url, {
      method,
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Request failed");
    return data;
  };

  const refreshWinsPanel = (w) => {
    if (!w) return;
    const set = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    };
    set("winsPendingCount", w.pending_count);
    set("winsAckedCount", w.acked_count);
    set("winsFailedAcks", w.failed_acks);
    set("winsRetryCount", w.retry_attempts);
    set("winsDupsBlocked", w.duplicates_blocked);
    set("winsLastSync", w.last_sync);
    if (w.priority_counts) {
      ["P0", "P1", "P2", "P3", "P4"].forEach((p) => set(`winsCount${p}`, w.priority_counts[p] || 0));
    }
    const netBadge = document.getElementById("winsNetBadge");
    if (netBadge && w.network) {
      netBadge.className = "badge " + (w.network.connected ? "badge-live" : "bg-danger");
      netBadge.textContent = w.network.connected ? "Simulated Network: ONLINE" : "Simulated Network: OFFLINE";
    }
    const tbody = document.getElementById("winsQueueTbody");
    if (tbody && Array.isArray(w.recent_queue)) {
      tbody.innerHTML = w.recent_queue.length === 0
        ? `<tr><td colspan="5" class="text-center text-muted">Queue empty.</td></tr>`
        : w.recent_queue.map((q) => `
          <tr>
            <td><span class="badge badge-${q.priority.toLowerCase()}">${q.priority}</span></td>
            <td><code>${q.record_uid}</code></td>
            <td>${q.device_uid}</td>
            <td>${q.record_type} (${q.payload_bytes}B)</td>
            <td><span class="badge bg-secondary">${q.status}</span>${q.last_error ? ` <span class="text-warning">${q.last_error}</span>` : ""}</td>
          </tr>
        `).join("");
    }
  };

  // Mode Switcher (Manual vs Automatic)
  const modeManualBtn = document.getElementById("modeManualBtn");
  const modeAutoBtn = document.getElementById("modeAutoBtn");
  const manualSection = document.getElementById("manualModeSection");
  const autoSection = document.getElementById("autoModeSection");
  if (modeManualBtn && modeAutoBtn) {
    modeManualBtn.addEventListener("click", () => {
      manualSection.classList.remove("d-none");
      autoSection.classList.add("d-none");
      modeManualBtn.classList.add("btn-teal");
      modeManualBtn.classList.remove("btn-outline-info");
      modeAutoBtn.classList.remove("btn-teal");
      modeAutoBtn.classList.add("btn-outline-info");
    });
    modeAutoBtn.addEventListener("click", () => {
      autoSection.classList.remove("d-none");
      manualSection.classList.add("d-none");
      modeAutoBtn.classList.add("btn-teal");
      modeAutoBtn.classList.remove("btn-outline-info");
      modeManualBtn.classList.remove("btn-teal");
      modeManualBtn.classList.add("btn-outline-info");
    });
  }

  // ---- Patient Management ----
  const refreshPatientsTable = async () => {
    const res = await fetch("/api/testing/patients", { credentials: "same-origin" });
    const data = await res.json();
    const tbody = document.getElementById("testPatientsTbody");
    const selectEls = document.querySelectorAll(".testing-patient-select");
    if (tbody && Array.isArray(data.patients)) {
      tbody.innerHTML = data.patients.map((p) => `
        <tr data-patient='${JSON.stringify(p).replace(/'/g, "&apos;")}'>
          <td><code>${p.patient_code || "PAT-" + p.id}</code></td>
          <td>${p.full_name} ${p.is_synthetic ? '<span class="badge badge-sim">TEST</span>' : '<span class="badge badge-live">Real</span>'}</td>
          <td>${p.age || "-"} / ${p.gender || "-"}</td>
          <td>${p.blood_group || "-"}</td>
          <td>${p.mobility_level || "-"}</td>
          <td class="text-end">
            ${p.is_synthetic ? `<button type="button" class="btn btn-outline-info btn-sm py-0 select-patient-btn" data-id="${p.id}">Edit</button>
            <button type="button" class="btn btn-outline-danger btn-sm py-0 delete-patient-btn" data-id="${p.id}">Delete</button>` : '<span class="text-muted">Protected</span>'}
          </td>
        </tr>
      `).join("");

      tbody.querySelectorAll(".select-patient-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          const p = JSON.parse(btn.closest("tr").getAttribute("data-patient"));
          document.getElementById("patEditDbId").value = p.id;
          document.getElementById("patCode").value = p.patient_code || "";
          document.getElementById("patName").value = p.full_name || "";
          document.getElementById("patAge").value = p.age || "";
          document.getElementById("patGender").value = p.gender || "";
          document.getElementById("patHeight").value = p.height_cm || "";
          document.getElementById("patWeight").value = p.weight_kg || "";
          document.getElementById("patBlood").value = p.blood_group || "";
          document.getElementById("patMobility").value = p.mobility_level || "";
          document.getElementById("patEmergency").value = p.emergency_contact || "";
          showFeedback(`Loaded synthetic patient ${p.patient_code} for editing.`, "info");
        });
      });

      tbody.querySelectorAll(".delete-patient-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!confirm("Delete this synthetic test patient and its linked synthetic records?")) return;
          try {
            const out = await apiPost(`/api/testing/patients/${btn.dataset.id}`, {}, "DELETE");
            showFeedback(out.message, "success");
            refreshPatientsTable();
          } catch (e) { showFeedback(e.message, "danger"); }
        });
      });
    }
    selectEls.forEach((sel) => {
      const prev = sel.value;
      sel.innerHTML = data.patients.map((p) => `<option value="${p.id}">${p.patient_code || "PAT-" + p.id} — ${p.full_name}${p.is_synthetic ? " [TEST]" : ""}</option>`).join("");
      if (prev) sel.value = prev;
    });
  };

  const getPatientPayload = () => ({
    patient_code: document.getElementById("patCode").value,
    full_name: document.getElementById("patName").value,
    age: document.getElementById("patAge").value,
    gender: document.getElementById("patGender").value,
    height_cm: document.getElementById("patHeight").value,
    weight_kg: document.getElementById("patWeight").value,
    blood_group: document.getElementById("patBlood").value,
    mobility_level: document.getElementById("patMobility").value,
    emergency_contact: document.getElementById("patEmergency").value,
    assigned_device: document.getElementById("patDevice").value,
  });

  document.getElementById("addPatientBtn")?.addEventListener("click", async () => {
    try {
      const out = await apiPost("/api/testing/patients", getPatientPayload(), "POST");
      document.getElementById("patEditDbId").value = out.patient.id;
      showFeedback(out.message, "success");
      refreshPatientsTable();
    } catch (e) { showFeedback(e.message, "danger"); }
  });

  document.getElementById("updatePatientBtn")?.addEventListener("click", async () => {
    const pid = document.getElementById("patEditDbId").value;
    if (!pid) { showFeedback("Select a synthetic patient from the table (Edit) first.", "warning"); return; }
    try {
      const out = await apiPost(`/api/testing/patients/${pid}`, getPatientPayload(), "PUT");
      showFeedback(out.message, "success");
      refreshPatientsTable();
    } catch (e) { showFeedback(e.message, "danger"); }
  });

  document.getElementById("deletePatientBtn")?.addEventListener("click", async () => {
    const pid = document.getElementById("patEditDbId").value;
    if (!pid) { showFeedback("Select a synthetic patient from the table (Edit) first.", "warning"); return; }
    if (!confirm("Delete selected synthetic test patient?")) return;
    try {
      const out = await apiPost(`/api/testing/patients/${pid}`, {}, "DELETE");
      document.getElementById("patEditDbId").value = "";
      showFeedback(out.message, "success");
      refreshPatientsTable();
    } catch (e) { showFeedback(e.message, "danger"); }
  });

  document.getElementById("viewPatientsBtn")?.addEventListener("click", async () => {
    await refreshPatientsTable();
    document.getElementById("testPatientsTableWrap")?.scrollIntoView({ behavior: "smooth" });
  });

  // ---- Health Generator ----
  const fillHealthInputs = (g) => {
    if (!g) return;
    document.getElementById("hlthHr").value = g.heart_rate ?? "";
    document.getElementById("hlthSpo2").value = g.spo2 ?? "";
    document.getElementById("hlthSys").value = g.systolic ?? "";
    document.getElementById("hlthDia").value = g.diastolic ?? "";
    document.getElementById("hlthTemp").value = g.temperature_c ?? "";
    document.getElementById("hlthGlucFast").value = g.glucose_fasting ?? "";
    document.getElementById("hlthGlucPost").value = g.glucose_post_meal ?? "";
    document.getElementById("hlthIrreg").value = g.irregular_heartbeat ?? "";
  };

  document.querySelectorAll("[data-health-mode]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const mode = btn.getAttribute("data-health-mode");
        const body = {
          mode,
          patient_id: document.getElementById("hlthPatientId").value,
          heart_rate: document.getElementById("hlthHr").value,
          spo2: document.getElementById("hlthSpo2").value,
          systolic: document.getElementById("hlthSys").value,
          diastolic: document.getElementById("hlthDia").value,
          temperature_c: document.getElementById("hlthTemp").value,
          glucose_fasting: document.getElementById("hlthGlucFast").value,
          glucose_post_meal: document.getElementById("hlthGlucPost").value,
          irregular_heartbeat: document.getElementById("hlthIrreg").value,
          count: 5,
        };
        const out = await apiPost("/api/testing/health", body);
        if (out.generated) fillHealthInputs(out.generated);
        showFeedback(out.message, "success");
        refreshWinsPanel(out.wins);
      } catch (e) {
        if (window.CalletonOfflineDB && (!navigator.onLine || (window.CalletonOfflineSync && !window.CalletonOfflineSync.isServerReachable()))) {
          const payload = {
            heart_rate: Number(document.getElementById("hlthHr").value || 78),
            spo2: Number(document.getElementById("hlthSpo2").value || 97),
            systolic: Number(document.getElementById("hlthSys").value || 120),
            diastolic: Number(document.getElementById("hlthDia").value || 80),
            temperature_c: Number(document.getElementById("hlthTemp").value || 36.8),
            glucose_fasting: Number(document.getElementById("hlthGlucFast").value || 95),
            notes: "[SYNTHETIC / PHONE OFFLINE] Saved from Testing page while disconnected",
          };
          const q = await window.CalletonOfflineDB.enqueueRecord({
            priority: "P2",
            record_type: "health_reading",
            patient_id: document.getElementById("hlthPatientId").value,
            payload,
            is_synthetic: true,
          });
          if (window.CalletonOfflineSync) await window.CalletonOfflineSync.updateGlobalBadges();
          showFeedback(`Server offline — saved synthetic reading ${q.queued.record_uid} in phone IndexedDB for WINS sync.`, "warning");
          return;
        }
        showFeedback(e.message, "danger");
      }
    });
  });

  // ---- Device Generator ----
  const fillDeviceInputs = (d) => {
    if (!d) return;
    document.getElementById("devBatPct").value = d.battery_percentage ?? "";
    document.getElementById("devBatVolt").value = d.battery_voltage ?? "";
    document.getElementById("devTemp").value = d.temperature_c ?? "";
    document.getElementById("devVib").value = d.vibration_level ?? "";
    document.getElementById("devLHip").value = d.left_hip_angle ?? "";
    document.getElementById("devRHip").value = d.right_hip_angle ?? "";
    document.getElementById("devLKnee").value = d.left_knee_angle ?? "";
    document.getElementById("devRKnee").value = d.right_knee_angle ?? "";
    document.getElementById("devPitch").value = d.waist_imu_pitch ?? "";
    document.getElementById("devRoll").value = d.waist_imu_roll ?? "";
    document.getElementById("devMotor").value = d.motor_status ?? "";
    document.getElementById("devSensor").value = d.sensor_status ?? "";
    document.getElementById("devConn").value = d.connection_status ?? "simulated";
  };

  document.querySelectorAll("[data-device-mode]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const mode = btn.getAttribute("data-device-mode");
        const out = await apiPost("/api/testing/device", {
          mode,
          device_uid: document.getElementById("devUidSelect").value,
          patient_id: document.getElementById("devPatientId").value,
          battery_percentage: document.getElementById("devBatPct").value,
          battery_voltage: document.getElementById("devBatVolt").value,
          temperature_c: document.getElementById("devTemp").value,
          vibration_level: document.getElementById("devVib").value,
          left_hip_angle: document.getElementById("devLHip").value,
          right_hip_angle: document.getElementById("devRHip").value,
          left_knee_angle: document.getElementById("devLKnee").value,
          right_knee_angle: document.getElementById("devRKnee").value,
          waist_imu_pitch: document.getElementById("devPitch").value,
          waist_imu_roll: document.getElementById("devRoll").value,
          motor_status: document.getElementById("devMotor").value,
          sensor_status: document.getElementById("devSensor").value,
          connection_status: document.getElementById("devConn").value,
        });
        if (out.generated) fillDeviceInputs(out.generated);
        showFeedback(out.message, "success");
        refreshWinsPanel(out.wins);
      } catch (e) {
        if (window.CalletonOfflineDB && (!navigator.onLine || (window.CalletonOfflineSync && !window.CalletonOfflineSync.isServerReachable()))) {
          const mode = btn.getAttribute("data-device-mode");
          const prio = ["abnormal", "low_battery", "overheating", "motor_fault", "sensor_disconnect"].includes(mode) ? "P1" : "P3";
          const q = await window.CalletonOfflineDB.enqueueRecord({
            priority: prio,
            record_type: "device_telemetry",
            patient_id: document.getElementById("devPatientId").value,
            device_uid: document.getElementById("devUidSelect").value,
            payload: {
              battery_percentage: Number(document.getElementById("devBatPct").value || 82),
              temperature_c: Number(document.getElementById("devTemp").value || 36),
              fault_status: mode === "normal" || mode === "reset" ? "Normal" : `[TEST OFFLINE] ${mode}`,
            },
            is_synthetic: true,
          });
          if (window.CalletonOfflineSync) await window.CalletonOfflineSync.updateGlobalBadges();
          showFeedback(`Server offline — queued device event ${q.queued.record_uid} (${prio}) in IndexedDB.`, "warning");
          return;
        }
        showFeedback(e.message, "danger");
      }
    });
  });

  // ---- Emergency & Priority Buttons ----
  document.querySelectorAll("[data-emg-kind]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const out = await apiPost("/api/testing/emergency", {
          kind: btn.getAttribute("data-emg-kind"),
          patient_id: document.getElementById("emgPatientId").value,
          device_uid: document.getElementById("emgDeviceUid").value,
        });
        const resBox = document.getElementById("emgResultBox");
        if (resBox) {
          resBox.classList.remove("d-none");
          resBox.innerHTML = `<span class="badge badge-${out.priority.toLowerCase()} me-2">${out.priority}</span> <strong>${out.type}</strong> · Record ID: <code>${out.record_uid}</code> · Delivery Status: <span class="badge bg-warning text-dark">${out.status}</span> <span class="badge badge-sim ms-1">TEST ALERT</span>`;
        }
        refreshWinsPanel(out.wins);
      } catch (e) {
        if (window.CalletonOfflineDB && (!navigator.onLine || (window.CalletonOfflineSync && !window.CalletonOfflineSync.isServerReachable()))) {
          const kind = btn.getAttribute("data-emg-kind");
          const prio = kind.split("_")[0];
          const pid = document.getElementById("emgPatientId").value;
          const devUid = document.getElementById("emgDeviceUid").value;
          let queuedItem;
          if (prio === "P0" && window.CalletonOfflineSync) {
            queuedItem = await window.CalletonOfflineSync.triggerOfflineEmergency({
              patient_id: pid,
              device_uid: devUid,
              message: `[TEST] Offline ${kind} triggered while disconnected`,
              is_synthetic: true,
            });
          } else {
            const res = await window.CalletonOfflineDB.enqueueRecord({
              priority: prio,
              record_type: "health_reading",
              patient_id: pid,
              device_uid: devUid,
              payload: { notes: `[TEST OFFLINE] ${kind}` },
              is_synthetic: true,
            });
            queuedItem = res.queued;
          }
          if (window.CalletonOfflineSync) await window.CalletonOfflineSync.updateGlobalBadges();
          const resBox = document.getElementById("emgResultBox");
          if (resBox && queuedItem) {
            resBox.classList.remove("d-none");
            resBox.innerHTML = `<span class="badge badge-${prio.toLowerCase()} me-2">${prio}</span> <strong>${kind} (OFFLINE INDEXEDDB)</strong> · ID: <code>${queuedItem.record_uid}</code> · Status: <span class="badge bg-warning text-dark">Pending Sync</span>`;
          }
          return;
        }
        showFeedback(e.message, "danger");
      }
    });
  });

  // ---- Automatic Data Generator (Batch & Interval with Stop) ----
  let autoTimer = null;
  let totalAutoGenerated = 0;
  const autoStartBtn = document.getElementById("autoGenStartBtn");
  const autoStopBtn = document.getElementById("autoGenStopBtn");
  const autoStatusEl = document.getElementById("autoGenStatus");

  const stopAutoGen = () => {
    if (autoTimer) { clearInterval(autoTimer); autoTimer = null; }
    if (autoStartBtn) autoStartBtn.disabled = false;
    if (autoStopBtn) autoStopBtn.disabled = true;
  };

  autoStopBtn?.addEventListener("click", () => {
    stopAutoGen();
    if (autoStatusEl) autoStatusEl.textContent += " (Stopped by user)";
  });

  autoStartBtn?.addEventListener("click", async () => {
    const totalCount = Math.min(500, parseInt(document.getElementById("autoCount").value, 10) || 10);
    const intervalMs = parseInt(document.getElementById("autoIntervalMs").value, 10) || 0;
    const patientId = document.getElementById("autoPatientId").value;
    const deviceUid = document.getElementById("autoDeviceUid").value;
    const dataType = document.getElementById("autoDataType").value;
    const scenario = document.getElementById("autoScenario").value;

    totalAutoGenerated = 0;
    if (intervalMs === 0) {
      try {
        autoStartBtn.disabled = true;
        const out = await apiPost("/api/testing/generate-batch", { patient_id: patientId, device_uid: deviceUid, count: totalCount, data_type: dataType, scenario });
        totalAutoGenerated = out.generated;
        if (autoStatusEl) autoStatusEl.textContent = `Generated ${out.generated} records (${out.queued} queued in WINS).`;
        refreshWinsPanel(out.wins);
      } catch (e) { showFeedback(e.message, "danger"); }
      finally { autoStartBtn.disabled = false; }
      return;
    }

    autoStartBtn.disabled = true;
    autoStopBtn.disabled = false;
    const chunkPerTick = Math.min(10, totalCount);
    autoTimer = setInterval(async () => {
      if (totalAutoGenerated >= totalCount) {
        stopAutoGen();
        if (autoStatusEl) autoStatusEl.textContent = `Completed ${totalAutoGenerated}/${totalCount} synthetic records.`;
        return;
      }
      const nextBatch = Math.min(chunkPerTick, totalCount - totalAutoGenerated);
      try {
        const out = await apiPost("/api/testing/generate-batch", { patient_id: patientId, device_uid: deviceUid, count: nextBatch, data_type: dataType, scenario });
        totalAutoGenerated += out.generated;
        if (autoStatusEl) autoStatusEl.textContent = `Streaming... ${totalAutoGenerated}/${totalCount} records generated.`;
        refreshWinsPanel(out.wins);
      } catch (e) {
        stopAutoGen();
        showFeedback(e.message, "danger");
      }
    }, intervalMs);
  });

  // ---- WINS Testing Controls ----
  document.querySelectorAll("[data-wins-action]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const out = await apiPost("/api/testing/wins-action", {
          action: btn.getAttribute("data-wins-action"),
          patient_id: document.getElementById("emgPatientId")?.value,
          device_uid: document.getElementById("emgDeviceUid")?.value,
          seed: document.getElementById("benchSeed")?.value || 42,
          scenario: document.getElementById("benchScenario")?.value || "short_windows",
        });
        showFeedback(out.message, "info");
        refreshWinsPanel(out.wins);
      } catch (e) { showFeedback(e.message, "danger"); }
    });
  });

  // ---- Performance Benchmark ----
  document.getElementById("runTestingBenchBtn")?.addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/testing/benchmark", {
        scenario: document.getElementById("benchScenario").value,
        seed: parseInt(document.getElementById("benchSeed").value, 10) || 42,
        use_synthetic_queue: document.getElementById("benchUseQueue").checked,
      });
      const s = res.systems;
      const tbody = document.getElementById("testingBenchTbody");
      if (tbody) {
        tbody.innerHTML = [
          ["FIFO", s.fifo],
          ["Fixed Priority", s.fixed_priority],
          ["WINS", s.wins],
        ].map(([name, m]) => `
          <tr>
            <td class="fw-bold">${name}</td>
            <td>${m.emergency_avg_latency_s !== null ? m.emergency_avg_latency_s + " s" : "Undelivered"}</td>
            <td>${m.emergency_success_rate_pct}%</td>
            <td>${m.important_delivery_ratio_pct}%</td>
            <td>${m.useful_payload_pct}% (${m.useful_payload_bytes} B)</td>
            <td>${m.recovery_rate_pct}%</td>
            <td>${m.data_loss_pct}%</td>
            <td>${m.duplicates_created} / ${m.duplicates_blocked} blocked</td>
          </tr>
        `).join("");
      }
      showFeedback(`Benchmark complete (${res.scenario}, seed=${res.seed}${res.used_synthetic_queue ? ", using generated synthetic queue" : ""}).`, "success");
    } catch (e) { showFeedback(e.message, "danger"); }
  });

  // ---- Safe Synthetic Cleanup ----
  document.querySelectorAll("[data-clear-scope]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const scope = btn.getAttribute("data-clear-scope");
      if (!confirm(`Confirm clearing synthetic '${scope}' data? Genuine patient records will NEVER be deleted.`)) return;
      try {
        const out = await apiPost("/api/testing/clear", { scope });
        showFeedback(out.message, "warning");
        refreshWinsPanel(out.wins);
        refreshPatientsTable();
      } catch (e) { showFeedback(e.message, "danger"); }
    });
  });

  // ---- Module 11: Network Monitor Simulators ----
  document.querySelectorAll("[data-net-sim]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const mode = btn.getAttribute("data-net-sim");
      const outEl = document.getElementById("testNetSimOut");
      if (!window.CalletonOfflineSync) return;
      await window.CalletonOfflineSync.setSimulatedNetworkMode(mode);
      const st = window.CalletonOfflineSync.getNetworkState();
      if (outEl) {
        outEl.innerHTML = `Condition: <strong>${st.condition}</strong> · RTT: <strong>${st.latencyMs !== null ? st.latencyMs + " ms" : "Offline"}</strong> · Mode: <code>${mode}</code>`;
      }
    });
  });

  // ---- Module 11: Patient & Device Identity Tests ----
  const idOut = document.getElementById("testIdentityOut");
  document.getElementById("testAutoPatBtn")?.addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/testing/patients", {
        full_name: `Identity Probe ${Math.floor(Math.random() * 900 + 100)}`,
        age: 54,
        gender: "Other",
      });
      refreshPatientsTable();
      if (idOut) idOut.innerHTML = `Generated Permanent ID: <code>${res.patient.patient_code}</code> (DB #${res.patient.id})`;
    } catch (e) { if (idOut) idOut.textContent = e.message; }
  });

  document.getElementById("testValidLookupBtn")?.addEventListener("click", async () => {
    try {
      const r = await fetch("/api/access/patient/CAL-PAT-1001", { credentials: "same-origin" });
      const d = await r.json();
      if (idOut) idOut.textContent = r.ok ? `Authorized Lookup OK: ${d.patient.patient_code} (${d.patient.full_name})` : `Blocked (${r.status}): ${d.error}`;
    } catch (e) { if (idOut) idOut.textContent = e.message; }
  });

  document.getElementById("testInvalidLookupBtn")?.addEventListener("click", async () => {
    const r = await fetch("/api/access/patient/CAL-PAT-99999", { credentials: "same-origin" });
    const d = await r.json();
    if (idOut) idOut.textContent = `Invalid ID Check (${r.status}): ${d.error}`;
  });

  document.getElementById("testDeviceLookupBtn")?.addEventListener("click", async () => {
    const r = await fetch("/api/access/device/CAL-DEV-2001", { credentials: "same-origin" });
    const d = await r.json();
    if (idOut) idOut.textContent = r.ok ? `Device Lookup OK: ${d.device.device_code} (${d.device.device_uid}) · Assigned Patient: ${d.assigned_patient_code || "None"}` : `Blocked (${r.status}): ${d.error}`;
  });

  // ---- Module 11: Quick PRIVOPS Check ----
  document.getElementById("testQuickPrivopsBtn")?.addEventListener("click", async () => {
    const outEl = document.getElementById("testPrivopsQuickOut");
    try {
      const res = await apiPost("/api/privops/text-test", {
        mode: "encrypt",
        full_name: "Rahul Sharma",
        phone_number: "9876543210",
        email: "rahul@example.com",
        home_address: "Bengaluru, Karnataka",
        patient_code: "CAL-PAT-1001",
      });
      const dec = await apiPost("/api/privops/decrypt-text", {
        report_uid: res.report.report_uid,
        ciphertext: res.ciphertext,
      });
      if (outEl) {
        outEl.innerHTML = `Detected <strong>${res.analysis.detected_count}</strong> fields (${res.analysis.risk_level}) · Report <code>${res.report.report_uid}</code> · Encryption &amp; Authorized Decrypt: <strong>${dec.encryption}</strong>`;
      }
    } catch (e) { if (outEl) outEl.textContent = e.message; }
  });

  refreshPatientsTable();
});

