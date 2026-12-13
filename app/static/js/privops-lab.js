/**
 * CALLETON PRIVOPS Manual Privacy Test Lab Controller
 * - Online: backend PII Detection/Masking + HKDF AES-256-GCM + Authorized Decrypt + Pillow Photo Redaction/Encryption
 * - Offline Fallback (TEST C): client-side PII Detection + Masking + Web Crypto AES-256-GCM + IndexedDB audit queuing
 */
document.addEventListener("DOMContentLoaded", () => {
  const labRoot = document.getElementById("privopsLabSection");
  if (!labRoot) return;

  let currentReportUid = null;
  let currentCiphertext = null;
  let currentOfflineKey = null;
  let currentVerifyUrl = null;
  let currentDecryptUrl = null;

  // Interactive Photo Region Selection State
  let selectedRegions = [];
  let loadedImgObj = null;
  let dragStart = null;

  const feedback = document.getElementById("privopsLabFeedback");
  const showFeedback = (msg, type = "info") => {
    if (!feedback) return;
    feedback.className = `alert alert-${type} small py-2 mb-3`;
    feedback.textContent = msg;
    feedback.classList.remove("d-none");
  };

  function appendReportRow(rep) {
    const tbody = document.getElementById("privopsReportsTbody");
    if (!tbody || !rep) return;
    if (tbody.querySelector("td[colspan]")) tbody.innerHTML = "";
    const riskCls = rep.risk_level === "HIGH" ? "bg-danger" : (rep.risk_level === "MODERATE" ? "bg-warning text-dark" : "bg-secondary");
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><code>${rep.report_uid}</code></td>
      <td class="text-uppercase">${rep.input_type}</td>
      <td>${rep.detected_count} field(s)</td>
      <td><span class="badge ${riskCls}">${rep.risk_level}</span></td>
      <td>${rep.protection_method}</td>
      <td>${rep.encryption_status}</td>
      <td>${new Date(rep.created_at).toLocaleTimeString()}</td>
    `;
    tbody.prepend(tr);
  }

  // Client-side offline PII detector + masker + WebCrypto AES-256-GCM (TEST C)
  function localDetectAndMask(payload) {
    const lines = [];
    if (payload.full_name) lines.push(`Name: ${payload.full_name}`);
    if (payload.phone_number) lines.push(`Phone: ${payload.phone_number}`);
    if (payload.email) lines.push(`Email: ${payload.email}`);
    if (payload.home_address) lines.push(`Address: ${payload.home_address}`);
    if (payload.patient_code) lines.push(`Patient ID: ${payload.patient_code}`);
    if (payload.date_of_birth) lines.push(`DOB: ${payload.date_of_birth}`);
    if (payload.custom_text) lines.push(payload.custom_text);
    const original = lines.join("\n");

    const detected = [];
    let masked = original;
    const emailRe = /\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/g;
    const phoneRe = /(?:\+?\d{1,3}[\s-]?)?\b\d{10}\b/g;
    const patRe = /\b(?:CAL-PAT-\d+|PAT-[A-Za-z0-9-]+|CAL-DEV-\d+)\b/gi;

    if (payload.full_name) {
      detected.push({ field_type: "full_name" });
      masked = masked.split(payload.full_name).join(
        payload.full_name.split(/\s+/).map((w) => w[0] + "****").join(" ")
      );
    }
    if (payload.home_address) {
      detected.push({ field_type: "home_address" });
      masked = masked.split(payload.home_address).join("[MASKED ADDRESS]");
    }
    (original.match(phoneRe) || []).forEach((m) => {
      detected.push({ field_type: "phone_number" });
      const d = m.replace(/\D/g, "");
      masked = masked.split(m).join(d.slice(0, 2) + "X".repeat(Math.max(4, d.length - 4)) + d.slice(-2));
    });
    (original.match(emailRe) || []).forEach((m) => {
      detected.push({ field_type: "email" });
      const [l, dom] = m.split("@");
      masked = masked.split(m).join(`${l.slice(0, 2)}***@${dom}`);
    });
    (original.match(patRe) || []).forEach((m) => {
      detected.push({ field_type: "patient_id" });
      masked = masked.split(m).join("CAL-PAT-****");
    });

    const risk = detected.length >= 3 ? "HIGH" : (detected.length >= 1 ? "MODERATE" : "LOW");
    return { original_text: original, detected_fields: detected, detected_count: detected.length, risk_level: risk, masked_text: masked };
  }

  async function runOfflineTextPrivacy(payload, mode) {
    const analysis = localDetectAndMask(payload);
    const uid = `OFFLINE-PRIV-${Date.now().toString(36).toUpperCase()}`;
    let ciphertext = null;
    currentOfflineKey = null;

    if (mode === "encrypt" && window.crypto && window.crypto.subtle) {
      currentOfflineKey = await window.crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
      const iv = window.crypto.getRandomValues(new Uint8Array(12));
      const ct = await window.crypto.subtle.encrypt({ name: "AES-GCM", iv }, currentOfflineKey, new TextEncoder().encode(analysis.original_text));
      const combined = new Uint8Array(iv.length + ct.byteLength);
      combined.set(iv, 0);
      combined.set(new Uint8Array(ct), iv.length);
      ciphertext = "OFFLINE-AES256GCM:" + btoa(String.fromCharCode(...combined));
    }

    if (window.CalletonOfflineDB) {
      await window.CalletonOfflineDB.enqueueRecord({
        priority: "P3",
        record_type: "privops_offline_audit",
        is_synthetic: true,
        payload: {
          action: "privops_offline_text_test",
          resource: `report:${uid}`,
          audit_status: "allowed",
          detected_count: analysis.detected_count,
        },
      });
      if (window.CalletonOfflineSync) await window.CalletonOfflineSync.updateGlobalBadges();
    }

    return {
      report: {
        report_uid: uid,
        input_type: "text",
        detected_count: analysis.detected_count,
        risk_level: analysis.risk_level,
        protection_method: mode === "encrypt" ? "Offline PII Mask + WebCrypto AES-256-GCM" : "Offline PII Detection + Masking",
        encryption_status: ciphertext ? "Encrypted Locally (AES-256-GCM)" : "Not Encrypted (Masking Only)",
        created_at: new Date().toISOString(),
      },
      analysis,
      ciphertext,
      offlineMode: true,
    };
  }

  async function runTextTest(mode) {
    const payload = {
      mode,
      full_name: document.getElementById("privFullName")?.value || "",
      phone_number: document.getElementById("privPhone")?.value || "",
      email: document.getElementById("privEmail")?.value || "",
      home_address: document.getElementById("privAddress")?.value || "",
      patient_code: document.getElementById("privPatCode")?.value || "",
      date_of_birth: document.getElementById("privDob")?.value || "",
      custom_text: document.getElementById("privCustomText")?.value || "",
    };

    let out;
    if (window.CalletonOfflineSync && !window.CalletonOfflineSync.isServerReachable()) {
      out = await runOfflineTextPrivacy(payload, mode);
    } else {
      try {
        const res = await fetch("/api/privops/text-test", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          credentials: "same-origin",
          body: JSON.stringify(payload),
        });
        out = await res.json();
        if (!res.ok) throw new Error(out.error || "Text privacy test failed");
        currentOfflineKey = null;
      } catch (_) {
        out = await runOfflineTextPrivacy(payload, mode);
      }
    }

    currentReportUid = out.report.report_uid;
    currentCiphertext = out.ciphertext || null;

    document.getElementById("privTextResultBox").classList.remove("d-none");
    document.getElementById("privDetectedCount").textContent = out.analysis.detected_count;
    const riskBadge = document.getElementById("privRiskBadge");
    riskBadge.textContent = out.analysis.risk_level;
    riskBadge.className = "badge " + (out.analysis.risk_level === "HIGH" ? "bg-danger" : (out.analysis.risk_level === "MODERATE" ? "bg-warning text-dark" : "bg-secondary"));
    document.getElementById("privDetectedList").textContent =
      out.analysis.detected_fields.map((f) => `${f.field_type}`).join(", ") || "None";
    document.getElementById("privMaskedPre").textContent = out.analysis.masked_text;

    const cipherWrap = document.getElementById("privCipherWrap");
    const decryptBtn = document.getElementById("privDecryptBtn");
    document.getElementById("privDecryptWrap").classList.add("d-none");
    if (out.ciphertext) {
      document.getElementById("privCipherPre").textContent = out.ciphertext;
      cipherWrap.classList.remove("d-none");
      decryptBtn.classList.remove("d-none");
    } else {
      cipherWrap.classList.add("d-none");
      decryptBtn.classList.add("d-none");
    }
    appendReportRow(out.report);
    showFeedback(
      `${out.offlineMode ? "[OFFLINE LOCAL] " : ""}PRIVOPS ${mode.toUpperCase()} test complete (${out.report.report_uid}).`,
      out.offlineMode ? "warning" : "success"
    );
  }

  document.getElementById("privMaskOnlyBtn")?.addEventListener("click", () => {
    runTextTest("mask").catch((e) => showFeedback(e.message, "danger"));
  });

  document.getElementById("privEncryptBtn")?.addEventListener("click", () => {
    runTextTest("encrypt").catch((e) => showFeedback(e.message, "danger"));
  });

  document.getElementById("privDecryptBtn")?.addEventListener("click", async () => {
    try {
      if (currentCiphertext && currentCiphertext.startsWith("OFFLINE-AES256GCM:") && currentOfflineKey) {
        const rawB64 = currentCiphertext.split("OFFLINE-AES256GCM:")[1];
        const bin = Uint8Array.from(atob(rawB64), (c) => c.charCodeAt(0));
        const iv = bin.slice(0, 12);
        const ct = bin.slice(12);
        const plainBuf = await window.crypto.subtle.decrypt({ name: "AES-GCM", iv }, currentOfflineKey, ct);
        document.getElementById("privDecryptPre").textContent = new TextDecoder().decode(plainBuf);
        document.getElementById("privDecryptWrap").classList.remove("d-none");
        showFeedback("Offline WebCrypto AES-256-GCM decryption verified.", "warning");
        return;
      }

      const res = await fetch("/api/privops/decrypt-text", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ report_uid: currentReportUid, ciphertext: currentCiphertext }),
      });
      const out = await res.json();
      if (!res.ok) throw new Error(out.error || "Decryption failed");
      document.getElementById("privDecryptPre").textContent = out.plaintext;
      document.getElementById("privDecryptWrap").classList.remove("d-none");
      showFeedback("Authorized AES-256-GCM decryption verified (audit logged).", "success");
    } catch (e) {
      showFeedback(e.message, "danger");
    }
  });

  // Interactive Photo Region Selection Canvas
  const photoInput = document.getElementById("privPhotoInput");
  const canvasWrap = document.getElementById("privInteractiveCanvasWrap");
  const regionCanvas = document.getElementById("privRegionCanvas");
  const regionCountEl = document.getElementById("privSelectedRegionCount");

  function redrawCanvas() {
    if (!regionCanvas || !loadedImgObj) return;
    const ctx = regionCanvas.getContext("2d");
    ctx.clearRect(0, 0, regionCanvas.width, regionCanvas.height);
    ctx.drawImage(loadedImgObj, 0, 0);
    ctx.strokeStyle = "#ef4444";
    ctx.lineWidth = 3;
    ctx.fillStyle = "rgba(239, 68, 68, 0.25)";
    selectedRegions.forEach((r) => {
      ctx.fillRect(r.x, r.y, r.w, r.h);
      ctx.strokeRect(r.x, r.y, r.w, r.h);
    });
    if (regionCountEl) regionCountEl.textContent = String(selectedRegions.length);
  }

  photoInput?.addEventListener("change", () => {
    const file = photoInput.files && photoInput.files[0];
    if (!file || !regionCanvas) return;
    selectedRegions = [];
    const reader = new FileReader();
    reader.onload = (ev) => {
      const img = new Image();
      img.onload = () => {
        loadedImgObj = img;
        regionCanvas.width = img.width;
        regionCanvas.height = img.height;
        canvasWrap.classList.remove("d-none");
        redrawCanvas();
      };
      img.src = ev.target.result;
    };
    reader.readAsDataURL(file);
  });

  regionCanvas?.addEventListener("mousedown", (e) => {
    if (!loadedImgObj) return;
    const rect = regionCanvas.getBoundingClientRect();
    const scaleX = regionCanvas.width / rect.width;
    const scaleY = regionCanvas.height / rect.height;
    dragStart = {
      x: (e.clientX - rect.left) * scaleX,
      y: (e.clientY - rect.top) * scaleY,
    };
  });

  regionCanvas?.addEventListener("mouseup", (e) => {
    if (!dragStart || !loadedImgObj) return;
    const rect = regionCanvas.getBoundingClientRect();
    const scaleX = regionCanvas.width / rect.width;
    const scaleY = regionCanvas.height / rect.height;
    const endX = (e.clientX - rect.left) * scaleX;
    const endY = (e.clientY - rect.top) * scaleY;
    const box = {
      x: Math.round(Math.min(dragStart.x, endX)),
      y: Math.round(Math.min(dragStart.y, endY)),
      w: Math.round(Math.abs(endX - dragStart.x)),
      h: Math.round(Math.abs(endY - dragStart.y)),
    };
    dragStart = null;
    if (box.w >= 8 && box.h >= 8) {
      selectedRegions.push(box);
      redrawCanvas();
    }
  });

  document.getElementById("privClearRegionsBtn")?.addEventListener("click", () => {
    selectedRegions = [];
    redrawCanvas();
  });

  document.getElementById("privPhotoForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!photoInput || !photoInput.files.length) return;
    const fd = new FormData();
    fd.append("photo", photoInput.files[0]);
    if (selectedRegions.length > 0) {
      fd.append("regions_json", JSON.stringify(selectedRegions));
    } else {
      fd.append("region_x", document.getElementById("privRegX")?.value || "20");
      fd.append("region_y", document.getElementById("privRegY")?.value || "20");
      fd.append("region_w", document.getElementById("privRegW")?.value || "180");
      fd.append("region_h", document.getElementById("privRegH")?.value || "60");
    }

    try {
      const res = await fetch("/api/privops/photo-test", {
        method: "POST",
        credentials: "same-origin",
        body: fd,
      });
      const out = await res.json();
      if (!res.ok) throw new Error(out.error || "Photo privacy processing failed");

      document.getElementById("privPhotoResultBox").classList.remove("d-none");
      document.getElementById("privOcrStatus").textContent = out.report.ocr_status;
      document.getElementById("privPhotoEncStatus").textContent = out.report.encryption_status;
      document.getElementById("privOrigImg").src = `${out.original_url}?t=${Date.now()}`;
      document.getElementById("privRedactedImg").src = `${out.redacted_url}?t=${Date.now()}`;
      currentVerifyUrl = out.verify_encrypted_url;
      currentDecryptUrl = out.decrypt_url;
      document.getElementById("privPhotoVerifyMsg").textContent = "";
      document.getElementById("privDecryptImgWrap").classList.add("d-none");
      appendReportRow(out.report);
      showFeedback(`Photo redacted copy & encrypted file saved (${out.report.report_uid}).`, "success");
    } catch (err) {
      showFeedback(`Photo privacy processing requires backend server connection (${err.message}).`, "danger");
    }
  });

  document.getElementById("privVerifyEncBtn")?.addEventListener("click", async () => {
    if (!currentVerifyUrl) return;
    const res = await fetch(currentVerifyUrl, { credentials: "same-origin" });
    const out = await res.json();
    document.getElementById("privPhotoVerifyMsg").textContent =
      `${out.message} Size: ${out.encrypted_bytes} bytes · Header hex: ${out.hex_preview}...`;
  });

  document.getElementById("privDecryptPhotoBtn")?.addEventListener("click", () => {
    if (!currentDecryptUrl) return;
    document.getElementById("privDecryptImg").src = `${currentDecryptUrl}?t=${Date.now()}`;
    document.getElementById("privDecryptImgWrap").classList.remove("d-none");
    showFeedback("Authorized photo decryption preview rendered from encrypted AES-256-GCM file.", "success");
  });

  document.getElementById("privopsClearTempBtn")?.addEventListener("click", async () => {
    if (!window.confirm("Remove all temporary PRIVOPS privacy test reports and temp images? Real patient records remain safe.")) return;
    const res = await fetch("/api/privops/clear-temp", { method: "POST", credentials: "same-origin" });
    const out = await res.json();
    document.getElementById("privopsReportsTbody").innerHTML =
      `<tr><td colspan="7" class="text-center text-muted">Temporary PRIVOPS reports cleared.</td></tr>`;
    document.getElementById("privTextResultBox").classList.add("d-none");
    document.getElementById("privPhotoResultBox").classList.add("d-none");
    showFeedback(out.message, "info");
  });
});
