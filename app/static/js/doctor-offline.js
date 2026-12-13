/**
 * CALLETON Offline Doctor Patient Record Access Controller
 * Uses Encrypted IndexedDB Dossiers + Expiring Offline Authorization Grants
 * when backend connectivity is offline.
 */
document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("doctorPatientSearchForm");
  const input = document.getElementById("doctorPatientSearchInput");
  const container = document.getElementById("offlineDoctorDossierContainer");
  const pill = document.getElementById("doctorAccessOfflinePill");

  if (!form || !input || !container || !window.CalletonOfflineDB) return;

  const updatePill = () => {
    const online = window.CalletonOfflineSync ? window.CalletonOfflineSync.isServerReachable() : navigator.onLine;
    if (pill) {
      pill.className = "badge " + (online ? "badge-live" : "bg-warning text-dark");
      pill.textContent = online ? "Online PRIVOPS" : "Offline Encrypted Cache";
    }
  };

  if (window.CalletonOfflineSync) {
    window.CalletonOfflineSync.onStatusChange(updatePill);
  }
  updatePill();

  function renderOfflineDossier(res) {
    container.classList.remove("d-none");
    if (!res.authorized) {
      container.innerHTML = `
        <div class="alert alert-danger border-danger fw-semibold" role="alert">
          <i class="fa-solid fa-shield-halved me-2"></i>${res.error}
        </div>`;
      return;
    }

    const d = res.dossier;
    const p = d.patient || {};
    const dxHtml = (d.diagnoses && d.diagnoses.length)
      ? d.diagnoses.map((x) => `<div class="border rounded p-2 mb-2 bg-light small"><strong>${x.disease_name}</strong> (${x.condition_type} · ${x.status})<div class="text-muted">Date: ${x.diagnosis_date || "No record"} · Treatment: ${x.treatment_summary || "No record"}</div><div>Hospitalization: ${x.hospitalization_info || "No record"}</div></div>`).join("")
      : `<div class="text-muted small">No record available</div>`;
    const alHtml = (d.allergies && d.allergies.length)
      ? d.allergies.map((a) => `<div class="border-bottom py-1 small"><span class="badge bg-danger me-1">${a.severity}</span> <strong>${a.allergen}</strong> — ${a.reaction}</div>`).join("")
      : `<div class="text-muted small">No record available</div>`;
    const medHtml = (d.medicines && d.medicines.length)
      ? d.medicines.map((m) => `<div class="border-bottom py-1 small"><strong>${m.name}</strong> (${m.dosage}, ${m.frequency}) · ${m.start_date || "?"} to ${m.end_date || "Ongoing"}</div>`).join("")
      : `<div class="text-muted small">No record available</div>`;
    const hrHtml = (d.health_history && d.health_history.length)
      ? d.health_history.slice(0, 8).map((r) => `<tr><td>${r.parameter_type}</td><td>${r.value_primary}${r.value_secondary !== null ? "/" + r.value_secondary : ""} ${r.unit || ""}</td><td>${r.recorded_at}</td></tr>`).join("")
      : `<tr><td colspan="3" class="text-muted">No record available</td></tr>`;

    container.innerHTML = `
      <div class="alert alert-warning border-warning small mb-3">
        <i class="fa-solid fa-cloud-bolt me-2"></i><strong>OFFLINE ENCRYPTED RECORD (Potentially Outdated)</strong> ·
        Last Synchronized: <strong>${new Date(res.synced_at).toLocaleString()}</strong> ·
        Offline Authorization Expires: <strong>${new Date(res.grant_expires_at).toLocaleString()}</strong> ·
        Records added on the server after last sync are unavailable offline.
      </div>
      <div class="med-card p-4 border-info mb-3">
        <span class="badge bg-info text-dark fw-bold me-2">${p.patient_code}</span>
        <span class="badge badge-sim">Decrypted from Local AES-256-GCM IndexedDB</span>
        <h5 class="fw-bold text-navy mt-2 mb-1">${p.full_name}</h5>
        <div class="small text-muted">DOB: ${p.date_of_birth || "Not specified"} · Age: ${p.age || "-"} · Phone: ${p.phone_number || "-"} · Emergency: ${p.emergency_contact || "-"}</div>
      </div>
      <div class="row g-3">
        <div class="col-lg-6"><div class="med-card p-3 h-100"><h6 class="fw-bold small text-teal">Cached Diseases &amp; Allergies</h6>${dxHtml}<div class="mt-2 fw-semibold small text-warning">Allergies</div>${alHtml}</div></div>
        <div class="col-lg-6"><div class="med-card p-3 h-100"><h6 class="fw-bold small text-info">Cached Medications &amp; Vitals</h6>${medHtml}<div class="table-responsive mt-2"><table class="table table-sm small mb-0"><thead><tr><th>Vital</th><th>Value</th><th>Time</th></tr></thead><tbody>${hrHtml}</tbody></table></div></div></div>
      </div>`;
  }

  form.addEventListener("submit", async (e) => {
    const isOnline = window.CalletonOfflineSync ? window.CalletonOfflineSync.isServerReachable() : navigator.onLine;
    if (isOnline) return; // Normal server-side PRIVOPS search runs when online

    e.preventDefault();
    const query = (input.value || "").trim().toUpperCase();
    if (!query) return;
    const res = await window.CalletonOfflineDB.getAuthorizedOfflineDossier(query);
    // Queue PRIVOPS audit log in IndexedDB so even offline views get audited when reconnected
    await window.CalletonOfflineDB.enqueueRecord({
      priority: "P3",
      record_type: "privops_offline_audit",
      is_synthetic: true,
      payload: {
        action: res.authorized ? "offline_doctor_access" : "offline_doctor_denied",
        resource: `patient:${query}`,
        audit_status: res.authorized ? "allowed" : "denied",
      },
    });
    if (window.CalletonOfflineSync) await window.CalletonOfflineSync.updateGlobalBadges();
    renderOfflineDossier(res);
  });
});

