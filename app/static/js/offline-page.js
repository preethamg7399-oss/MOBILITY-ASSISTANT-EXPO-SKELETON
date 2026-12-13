/**
 * CALLETON /offline Console Page Controller
 * Works 100% offline using CalletonOfflineDB (IndexedDB) + CalletonOfflineSync.
 */
document.addEventListener("DOMContentLoaded", async () => {
  const root = document.getElementById("offlineConsoleRoot");
  if (!root || !window.CalletonOfflineDB) return;

  const DB = window.CalletonOfflineDB;
  const Sync = window.CalletonOfflineSync;

  const feedbackBox = document.getElementById("offlineFeedbackBox");
  const showFeedback = (msg, type = "info") => {
    if (!feedbackBox) return;
    feedbackBox.className = `alert alert-${type} small py-2 mb-3`;
    feedbackBox.textContent = msg;
    feedbackBox.classList.remove("d-none");
  };

  function populatePatients(patients) {
    const selects = document.querySelectorAll(".offline-patient-select");
    selects.forEach((sel) => {
      const prev = sel.value;
      if (!patients || !patients.length) {
        sel.innerHTML = `<option value="1">PAT-1 — Cached Default / Local Synthetic</option>`;
        return;
      }
      sel.innerHTML = patients
        .map((p) => {
          const code = p.patient_code || `PAT-${p.id}`;
          const tag = p.is_synthetic ? " [TEST]" : "";
          return `<option value="${p.id}">${code} — ${p.full_name}${tag}</option>`;
        })
        .join("");
      if (prev && Array.from(sel.options).some((o) => o.value === prev)) {
        sel.value = prev;
      }
    });
  }

  async function renderAll() {
    const stats = await DB.getStats();
    const reachable = Sync ? Sync.isServerReachable() : navigator.onLine;

    const netPill = document.getElementById("offlinePageNetPill");
    if (netPill) {
      netPill.className = "badge px-3 py-2 " + (reachable ? "badge-live" : "bg-danger");
      netPill.textContent = reachable ? "Server: ONLINE" : "Server: OFFLINE (Local IndexedDB)";
    }

    const pendPill = document.getElementById("offlinePagePendingPill");
    if (pendPill) {
      pendPill.textContent = `Pending Queue: ${stats.pendingCount}`;
      pendPill.className = "badge px-3 py-2 " + (stats.priorityCounts.P0 > 0 ? "bg-danger" : "bg-warning text-dark");
    }

    const lastSyncEl = document.getElementById("offlineLastSyncLabel");
    if (lastSyncEl) {
      lastSyncEl.textContent = stats.meta.last_sync_at
        ? `Last Sync: ${new Date(stats.meta.last_sync_at).toLocaleString()} (${stats.meta.last_sync_summary || ""})`
        : "Last Sync: Never";
    }

    const pBar = document.getElementById("offlinePrioCountsBar");
    if (pBar) {
      pBar.innerHTML = ["P0", "P1", "P2", "P3", "P4"]
        .map((p) => `<span class="badge badge-${p.toLowerCase()}">${p}:${stats.priorityCounts[p] || 0}</span>`)
        .join("");
    }

    populatePatients(stats.patients);

    // Queue table
    const qBody = document.getElementById("offlineQueueTbody");
    if (qBody) {
      qBody.innerHTML = !stats.pendingItems.length
        ? `<tr><td colspan="5" class="text-center text-muted">All local records acknowledged. Queue empty.</td></tr>`
        : stats.pendingItems
            .map(
              (item) => `
          <tr>
            <td><span class="badge badge-${item.priority.toLowerCase()}">${item.priority}</span></td>
            <td><code>${item.record_uid}</code></td>
            <td>${item.record_type}</td>
            <td>${new Date(item.recorded_at).toLocaleTimeString()}</td>
            <td><span class="badge bg-secondary">${item.status}</span>${item.attempts ? ` <small class="text-warning">(try ${item.attempts})</small>` : ""}</td>
          </tr>`
            )
            .join("");
    }

    // Emergencies table
    const eBody = document.getElementById("offlineEmergenciesTbody");
    if (eBody) {
      eBody.innerHTML = !stats.emergencies.length
        ? `<tr><td colspan="4" class="text-center text-muted">No emergency records stored locally.</td></tr>`
        : stats.emergencies
            .slice(0, 15)
            .map(
              (e) => `
          <tr>
            <td><span class="badge badge-p0">${e.severity || "P0"}</span></td>
            <td><div>${e.message}</div><code class="text-muted">${e.record_uid}</code></td>
            <td>${
              e.sync_status === "acknowledged" || e.sync_status === "acknowledged_duplicate_prevented"
                ? '<span class="badge badge-live">ACKed</span>'
                : '<span class="badge bg-warning text-dark">Local Only (Not Delivered)</span>'
            }</td>
            <td>${new Date(e.created_at).toLocaleTimeString()}</td>
          </tr>`
            )
            .join("");
    }

    // Health readings table
    const hBody = document.getElementById("offlineHealthTbody");
    if (hBody) {
      hBody.innerHTML = !stats.health.length
        ? `<tr><td colspan="4" class="text-center text-muted">No cached or offline readings yet.</td></tr>`
        : stats.health
            .slice(0, 20)
            .map((h) => {
              let summary = "";
              if (h.payload) {
                summary = `HR ${h.payload.heart_rate ?? "-"} · SpO2 ${h.payload.spo2 ?? "-"}% · Temp ${h.payload.temperature_c ?? "-"}°C`;
              } else {
                summary = `${h.parameter_type}: ${h.value_primary}${h.value_secondary ? "/" + h.value_secondary : ""} ${h.unit || ""}`;
              }
              return `
          <tr>
            <td><code>${h.record_uid}</code></td>
            <td>${summary}</td>
            <td>${h.is_synthetic ? '<span class="badge badge-sim">SYNTHETIC</span>' : '<span class="badge badge-live">Genuine</span>'}</td>
            <td><span class="badge ${h.sync_status === "pending_offline" ? "bg-warning text-dark" : "bg-secondary"}">${h.sync_status}</span></td>
          </tr>`;
            })
            .join("");
    }
  }

  // Controls
  document.getElementById("offlineCheckConnBtn")?.addEventListener("click", async () => {
    const up = await Sync.checkServerReachability();
    await renderAll();
    showFeedback(up ? "Server reachable (/api/offline/ping OK)." : "Server unreachable — running genuinely offline on IndexedDB.", up ? "success" : "warning");
  });

  document.getElementById("offlineBootstrapBtn")?.addEventListener("click", async () => {
    const res = await Sync.bootstrapFromServer();
    await renderAll();
    if (res.ok) showFeedback(`Downloaded ${res.data.patients.length} patient(s) and cached for offline operation.`, "success");
    else showFeedback("Could not download snapshot (offline or sign-in required).", "warning");
  });

  document.getElementById("offlineSyncNowBtn")?.addEventListener("click", async () => {
    const res = await Sync.syncPendingQueue();
    await renderAll();
    if (res.offline) showFeedback("Still offline — records safely preserved in IndexedDB until connectivity returns.", "warning");
    else showFeedback(`WINS Sync finished: ${res.synced} ACKed, ${res.duplicatesBlocked || 0} duplicates blocked, ${res.failed || 0} failed.`, res.failed ? "warning" : "success");
  });

  document.getElementById("offlineEnableNotifBtn")?.addEventListener("click", async () => {
    await Sync.requestNotificationPermission();
    const ok = await Sync.triggerLocalBrowserNotification(
      "CALLETON Offline Alerts Ready",
      "Local emergency warnings are enabled on this Android device."
    );
    showFeedback(ok ? "Local browser notifications enabled." : "Notification permission denied or unsupported in this browser context.", ok ? "success" : "warning");
  });

  document.getElementById("triggerOfflineEmergencyBtn")?.addEventListener("click", async () => {
    const pid = document.getElementById("offlineEmgPatient")?.value || 1;
    const note = document.getElementById("offlineEmgNote")?.value.trim();
    const q = await Sync.triggerOfflineEmergency({
      patient_id: pid,
      device_uid: document.getElementById("offlineDeviceSelect")?.value || "PHONE-PWA",
      message: note || "[TEST] Local P0 Emergency triggered offline on Android phone",
      is_synthetic: true,
    });
    await renderAll();
    showFeedback(
      `P0 Emergency ${q.record_uid} saved in IndexedDB! Local warning active; NOT delivered remotely while disconnected.`,
      "danger"
    );
  });

  document.getElementById("offFillNormalBtn")?.addEventListener("click", () => {
    document.getElementById("offHr").value = Math.floor(66 + Math.random() * 22);
    document.getElementById("offSpo2").value = (96.5 + Math.random() * 3).toFixed(1);
    document.getElementById("offTemp").value = (36.4 + Math.random() * 0.6).toFixed(1);
    document.getElementById("offSys").value = Math.floor(112 + Math.random() * 14);
    document.getElementById("offDia").value = Math.floor(72 + Math.random() * 10);
    document.getElementById("offBattery").value = (75 + Math.random() * 20).toFixed(1);
    document.getElementById("offPriority").value = "P2";
  });

  document.getElementById("offFillAbnormalBtn")?.addEventListener("click", () => {
    document.getElementById("offHr").value = Math.floor(136 + Math.random() * 24);
    document.getElementById("offSpo2").value = (85.0 + Math.random() * 5).toFixed(1);
    document.getElementById("offTemp").value = (38.7 + Math.random() * 1.1).toFixed(1);
    document.getElementById("offSys").value = Math.floor(165 + Math.random() * 25);
    document.getElementById("offDia").value = Math.floor(100 + Math.random() * 14);
    document.getElementById("offBattery").value = (11.5 + Math.random() * 5).toFixed(1);
    document.getElementById("offPriority").value = "P1";
  });

  document.getElementById("offlineReadingForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const pid = document.getElementById("offlinePatientSelect")?.value || 1;
    const devUid = document.getElementById("offlineDeviceSelect")?.value || "EXO-001";
    const prio = document.getElementById("offPriority")?.value || "P2";
    const payload = {
      heart_rate: Number(document.getElementById("offHr").value),
      spo2: Number(document.getElementById("offSpo2").value),
      temperature_c: Number(document.getElementById("offTemp").value),
      systolic: Number(document.getElementById("offSys").value),
      diastolic: Number(document.getElementById("offDia").value),
      battery_percentage: Number(document.getElementById("offBattery").value),
      notes: `[SYNTHETIC / PHONE OFFLINE] ${document.getElementById("offNotes").value || ""}`.trim(),
    };
    const res = await DB.enqueueRecord({
      priority: prio,
      record_type: "health_reading",
      patient_id: pid,
      device_uid: devUid,
      payload,
      is_synthetic: true,
    });
    await Sync.updateGlobalBadges();
    await renderAll();
    showFeedback(
      `Saved synthetic reading ${res.queued.record_uid} (${prio}) to phone IndexedDB. Pending sync: ${(await DB.getStats()).pendingCount}.`,
      "success"
    );
    if (Sync.isServerReachable()) {
      await Sync.syncPendingQueue();
      await renderAll();
    }
  });

  document.getElementById("offlineClearSyntheticBtn")?.addEventListener("click", async () => {
    if (!window.confirm("Clear local synthetic records and synthetic pending queue from this phone? Server genuine data is unaffected.")) return;
    await DB.clearLocalSyncedAndSynthetic();
    await Sync.updateGlobalBadges();
    await renderAll();
    showFeedback("Cleared phone synthetic cache.", "info");
  });

  if (Sync) {
    Sync.onStatusChange(() => {
      renderAll();
    });
  }

  await renderAll();
});

