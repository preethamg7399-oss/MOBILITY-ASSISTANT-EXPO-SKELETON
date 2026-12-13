/**
 * CALLETON Phone-Local IndexedDB Storage Engine (calleton_offline_v1 -> v2)
 * Stores pending WINS queue records, local vitals/emergencies, BLE telemetry,
 * and AES-256-GCM encrypted clinical dossiers gated by time-limited Offline Authorization Grants.
 * Never stores unencrypted medical records in localStorage.
 */
(function (global) {
  const DB_NAME = "calleton_offline_v1";
  const DB_VERSION = 2;
  const STORES = {
    PATIENTS: "patients",
    DEVICES: "devices",
    HEALTH: "health_records",
    EMERGENCIES: "emergencies",
    QUEUE: "sync_queue",
    META: "sync_meta",
    CRYPTO_KEYS: "crypto_keys",
    ENCRYPTED_DOSSIERS: "encrypted_dossiers",
    GRANTS: "offline_grants",
  };
  const PRIORITY_MAP = { P0: 0, P1: 1, P2: 2, P3: 3, P4: 4 };

  let _dbPromise = null;

  function openDb() {
    if (_dbPromise) return _dbPromise;
    _dbPromise = new Promise((resolve, reject) => {
      if (!("indexedDB" in global)) {
        reject(new Error("IndexedDB is not supported on this browser."));
        return;
      }
      const req = global.indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = (event) => {
        const db = event.target.result;
        if (!db.objectStoreNames.contains(STORES.PATIENTS)) {
          db.createObjectStore(STORES.PATIENTS, { keyPath: "id" });
        }
        if (!db.objectStoreNames.contains(STORES.DEVICES)) {
          db.createObjectStore(STORES.DEVICES, { keyPath: "device_uid" });
        }
        if (!db.objectStoreNames.contains(STORES.HEALTH)) {
          const hs = db.createObjectStore(STORES.HEALTH, { keyPath: "record_uid" });
          hs.createIndex("patient_id", "patient_id", { unique: false });
          hs.createIndex("recorded_at", "recorded_at", { unique: false });
        }
        if (!db.objectStoreNames.contains(STORES.EMERGENCIES)) {
          const es = db.createObjectStore(STORES.EMERGENCIES, { keyPath: "record_uid" });
          es.createIndex("patient_id", "patient_id", { unique: false });
          es.createIndex("created_at", "created_at", { unique: false });
        }
        if (!db.objectStoreNames.contains(STORES.QUEUE)) {
          const qs = db.createObjectStore(STORES.QUEUE, { keyPath: "record_uid" });
          qs.createIndex("status", "status", { unique: false });
          qs.createIndex("priority_rank", "priority_rank", { unique: false });
          qs.createIndex("recorded_at", "recorded_at", { unique: false });
        }
        if (!db.objectStoreNames.contains(STORES.META)) {
          db.createObjectStore(STORES.META, { keyPath: "key" });
        }
        if (!db.objectStoreNames.contains(STORES.CRYPTO_KEYS)) {
          db.createObjectStore(STORES.CRYPTO_KEYS, { keyPath: "key_id" });
        }
        if (!db.objectStoreNames.contains(STORES.ENCRYPTED_DOSSIERS)) {
          db.createObjectStore(STORES.ENCRYPTED_DOSSIERS, { keyPath: "patient_code" });
        }
        if (!db.objectStoreNames.contains(STORES.GRANTS)) {
          db.createObjectStore(STORES.GRANTS, { keyPath: "grant_id" });
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error || new Error("IndexedDB open failed."));
    });
    return _dbPromise;
  }

  async function withStore(storeName, mode, callback) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, mode);
      const store = tx.objectStore(storeName);
      let result;
      try {
        result = callback(store, tx);
      } catch (err) {
        reject(err);
        return;
      }
      tx.oncomplete = () => resolve(result && result.result !== undefined ? result.result : result);
      tx.onerror = () => reject(tx.error || new Error("IndexedDB transaction failed."));
    });
  }

  function generateUid(priority = "P2", prefix = "MOB") {
    const p = PRIORITY_MAP[priority] !== undefined ? priority : "P2";
    const ts = Date.now().toString(36).toUpperCase();
    let rnd = "";
    if (global.crypto && global.crypto.getRandomValues) {
      const arr = new Uint32Array(2);
      global.crypto.getRandomValues(arr);
      rnd = (arr[0].toString(16) + arr[1].toString(16)).slice(0, 8).toUpperCase();
    } else {
      rnd = Math.random().toString(16).slice(2, 10).toUpperCase();
    }
    return `${prefix}-${p}-${ts}-${rnd}`;
  }

  async function getAll(storeName) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, "readonly");
      const req = tx.objectStore(storeName).getAll();
      req.onsuccess = () => resolve(req.result || []);
      req.onerror = () => reject(req.error);
    });
  }

  async function getOne(storeName, key) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, "readonly");
      const req = tx.objectStore(storeName).get(key);
      req.onsuccess = () => resolve(req.result || null);
      req.onerror = () => reject(req.error);
    });
  }

  async function putOne(storeName, value) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, "readwrite");
      const req = tx.objectStore(storeName).put(value);
      req.onsuccess = () => resolve(value);
      req.onerror = () => reject(req.error);
    });
  }

  // Non-exportable Web Crypto AES-256-GCM key persisted safely in IndexedDB (not localStorage)
  async function _getOrCreateLocalCryptoKey() {
    if (!global.crypto || !global.crypto.subtle) return null;
    const row = await getOne(STORES.CRYPTO_KEYS, "dossier_aes_gcm");
    if (row && row.cryptoKey) return row.cryptoKey;
    const key = await global.crypto.subtle.generateKey(
      { name: "AES-GCM", length: 256 },
      false,
      ["encrypt", "decrypt"]
    );
    await putOne(STORES.CRYPTO_KEYS, { key_id: "dossier_aes_gcm", cryptoKey: key, created_at: new Date().toISOString() });
    return key;
  }

  async function _encryptJsonObj(obj) {
    const key = await _getOrCreateLocalCryptoKey();
    if (!key) throw new Error("Web Crypto SubtleCrypto unavailable for local encryption.");
    const iv = global.crypto.getRandomValues(new Uint8Array(12));
    const encoded = new TextEncoder().encode(JSON.stringify(obj));
    const cipherBuf = await global.crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, encoded);
    return {
      iv: Array.from(iv),
      ciphertext: Array.from(new Uint8Array(cipherBuf)),
    };
  }

  async function _decryptJsonObj(enc) {
    const key = await _getOrCreateLocalCryptoKey();
    if (!key) throw new Error("Web Crypto SubtleCrypto unavailable for local decryption.");
    const iv = new Uint8Array(enc.iv);
    const ct = new Uint8Array(enc.ciphertext);
    const plainBuf = await global.crypto.subtle.decrypt({ name: "AES-GCM", iv }, key, ct);
    return JSON.parse(new TextDecoder().decode(plainBuf));
  }

  async function replaceSnapshot(patients, devices, vitals, emergencies, dossiers, offlineGrant) {
    const db = await openDb();
    await new Promise((resolve, reject) => {
      const tx = db.transaction([STORES.PATIENTS, STORES.DEVICES], "readwrite");
      const ps = tx.objectStore(STORES.PATIENTS);
      const ds = tx.objectStore(STORES.DEVICES);
      ps.clear();
      ds.clear();
      // Store only lightweight non-clinical directory index in PATIENTS store
      (patients || []).forEach((p) => ps.put({
        id: p.id,
        patient_code: p.patient_code,
        full_name: p.full_name,
        is_synthetic: p.is_synthetic,
      }));
      (devices || []).forEach((d) => ds.put(d));
      tx.oncomplete = resolve;
      tx.onerror = () => reject(tx.error);
    });

    // Save time-limited Offline Authorization Grant cleanly
    if (offlineGrant) {
      await putOne(STORES.GRANTS, { grant_id: "active_grant", ...offlineGrant });
    }

    // Encrypt full clinical dossiers in IndexedDB (AES-256-GCM)
    if (Array.isArray(dossiers)) {
      await withStore(STORES.ENCRYPTED_DOSSIERS, "readwrite", (s) => s.clear());
      for (const dos of dossiers) {
        if (!dos || !dos.patient || !dos.patient.patient_code) continue;
        const encrypted = await _encryptJsonObj(dos);
        await putOne(STORES.ENCRYPTED_DOSSIERS, {
          patient_code: String(dos.patient.patient_code).toUpperCase(),
          patient_id: dos.patient.id,
          encrypted,
          synced_at: new Date().toISOString(),
        });
      }
    }

    for (const v of vitals || []) {
      const uid = `SRV-HR-${v.id}`;
      const existing = await getOne(STORES.HEALTH, uid);
      if (!existing) {
        await putOne(STORES.HEALTH, {
          record_uid: uid,
          patient_id: v.patient_id,
          parameter_type: v.parameter_type,
          value_primary: v.value_primary,
          value_secondary: v.value_secondary,
          unit: v.unit,
          is_synthetic: Boolean(v.is_simulated),
          recorded_at: v.recorded_at,
          sync_status: "server_cached",
        });
      }
    }
    for (const e of emergencies || []) {
      const uid = e.alert_uid || `SRV-EMG-${e.id}`;
      const existing = await getOne(STORES.EMERGENCIES, uid);
      if (!existing) {
        await putOne(STORES.EMERGENCIES, {
          record_uid: uid,
          patient_id: e.patient_id,
          severity: e.severity,
          alert_type: e.alert_type,
          message: e.message,
          reason: e.reason,
          is_synthetic: Boolean(e.is_simulated),
          created_at: e.created_at,
          sync_status: e.remote_delivery_status === "acknowledged" ? "acknowledged" : "server_cached",
        });
      }
    }
    await putOne(STORES.META, { key: "last_bootstrap_at", value: new Date().toISOString() });
  }

  async function verifyOfflineGrant() {
    const grant = await getOne(STORES.GRANTS, "active_grant");
    if (!grant) {
      return { valid: false, reason: "No offline authorization grant downloaded. Sign in online first to authorize offline access." };
    }
    const expMs = Date.parse(grant.expires_at);
    if (!expMs || Date.now() > expMs) {
      return { valid: false, expired: true, grant, reason: "Offline authorization grant has expired. Reconnect to CALLETON server to renew authorization." };
    }
    return { valid: true, grant };
  }

  async function setOfflineGrantExpiryForTest(isoString) {
    const grant = await getOne(STORES.GRANTS, "active_grant");
    if (!grant) return null;
    grant.expires_at = isoString;
    await putOne(STORES.GRANTS, grant);
    return grant;
  }

  async function getAuthorizedOfflineDossier(patientCodeQuery) {
    const auth = await verifyOfflineGrant();
    if (!auth.valid) {
      return { authorized: false, error: auth.reason, expired: Boolean(auth.expired) };
    }
    const code = String(patientCodeQuery || "").trim().toUpperCase();
    const grant = auth.grant;
    const allowedCodes = (grant.authorized_patient_codes || []).map((c) => String(c).toUpperCase());
    if (!allowedCodes.includes(code)) {
      return { authorized: false, error: "Access denied. You are not authorized to view this patient's offline record." };
    }
    const row = await getOne(STORES.ENCRYPTED_DOSSIERS, code);
    if (!row || !row.encrypted) {
      return { authorized: false, error: `Patient '${code}' was not cached locally before going offline.` };
    }
    const dossier = await _decryptJsonObj(row.encrypted);
    return {
      authorized: true,
      dossier,
      synced_at: row.synced_at,
      grant_expires_at: grant.expires_at,
    };
  }

  async function enqueueRecord({
    record_uid = null,
    priority = "P2",
    record_type = "health_reading",
    patient_id = null,
    device_uid = "PHONE-PWA",
    payload = {},
    is_synthetic = true,
    recorded_at = null,
  }) {
    const prio = PRIORITY_MAP[priority] !== undefined ? priority : "P2";
    const uid = record_uid || generateUid(prio);
    const existing = await getOne(STORES.QUEUE, uid);
    if (existing) {
      return { queued: existing, duplicate: true };
    }
    const ts = recorded_at || new Date().toISOString();
    const item = {
      record_uid: uid,
      priority: prio,
      priority_rank: PRIORITY_MAP[prio],
      record_type,
      patient_id: patient_id ? Number(patient_id) : null,
      device_uid: String(device_uid || "PHONE-PWA").toUpperCase(),
      payload,
      is_synthetic: Boolean(is_synthetic),
      recorded_at: ts,
      status: "pending",
      attempts: 0,
      last_error: null,
      acked_at: null,
    };
    await putOne(STORES.QUEUE, item);

    if (record_type === "emergency_alert") {
      await putOne(STORES.EMERGENCIES, {
        record_uid: uid,
        patient_id: item.patient_id,
        device_uid: item.device_uid,
        severity: prio,
        alert_type: payload.alert_type || "offline_phone_emergency",
        message: payload.message || "Offline Emergency Triggered",
        reason: payload.reason || "Saved locally in IndexedDB while disconnected",
        is_synthetic: item.is_synthetic,
        created_at: ts,
        sync_status: "pending_offline",
      });
    } else if (record_type === "health_reading") {
      await putOne(STORES.HEALTH, {
        record_uid: uid,
        patient_id: item.patient_id,
        device_uid: item.device_uid,
        payload,
        is_synthetic: item.is_synthetic,
        recorded_at: ts,
        sync_status: "pending_offline",
      });
    }
    return { queued: item, duplicate: false };
  }

  async function getPendingQueueSorted() {
    const all = await getAll(STORES.QUEUE);
    return all
      .filter((i) => i.status === "pending" || i.status === "failed")
      .sort((a, b) => {
        if (a.priority_rank !== b.priority_rank) return a.priority_rank - b.priority_rank;
        return String(a.recorded_at).localeCompare(String(b.recorded_at));
      });
  }

  async function markAcknowledged(record_uid, serverTime, isDuplicate = false) {
    const item = await getOne(STORES.QUEUE, record_uid);
    if (item) {
      await withStore(STORES.QUEUE, "readwrite", (store) => store.delete(record_uid));
    }
    const emg = await getOne(STORES.EMERGENCIES, record_uid);
    if (emg) {
      emg.sync_status = isDuplicate ? "acknowledged_duplicate_prevented" : "acknowledged";
      emg.acked_at = serverTime || new Date().toISOString();
      await putOne(STORES.EMERGENCIES, emg);
    }
    const hr = await getOne(STORES.HEALTH, record_uid);
    if (hr) {
      hr.sync_status = "acknowledged";
      hr.acked_at = serverTime || new Date().toISOString();
      await putOne(STORES.HEALTH, hr);
    }
  }

  async function markFailedAttempt(record_uid, errMsg) {
    const item = await getOne(STORES.QUEUE, record_uid);
    if (!item) return;
    item.status = "failed";
    item.attempts = (item.attempts || 0) + 1;
    item.last_error = errMsg || "Server unreachable or unacknowledged";
    item.last_attempt_at = new Date().toISOString();
    await putOne(STORES.QUEUE, item);
  }

  async function clearLocalSyncedAndSynthetic() {
    const db = await openDb();
    const queue = await getAll(STORES.QUEUE);
    const hrs = await getAll(STORES.HEALTH);
    const emgs = await getAll(STORES.EMERGENCIES);
    await new Promise((resolve, reject) => {
      const tx = db.transaction([STORES.QUEUE, STORES.HEALTH, STORES.EMERGENCIES], "readwrite");
      const qs = tx.objectStore(STORES.QUEUE);
      const hs = tx.objectStore(STORES.HEALTH);
      const es = tx.objectStore(STORES.EMERGENCIES);
      queue.filter((x) => x.is_synthetic).forEach((x) => qs.delete(x.record_uid));
      hrs.filter((x) => x.is_synthetic || String(x.record_uid).startsWith("MOB-")).forEach((x) => hs.delete(x.record_uid));
      emgs.filter((x) => x.is_synthetic || String(x.record_uid).startsWith("MOB-")).forEach((x) => es.delete(x.record_uid));
      tx.oncomplete = resolve;
      tx.onerror = () => reject(tx.error);
    });
  }

  async function getStats() {
    const pending = await getPendingQueueSorted();
    const patients = await getAll(STORES.PATIENTS);
    const devices = await getAll(STORES.DEVICES);
    const health = await getAll(STORES.HEALTH);
    const emergencies = await getAll(STORES.EMERGENCIES);
    const dossiers = await getAll(STORES.ENCRYPTED_DOSSIERS);
    const grant = await getOne(STORES.GRANTS, "active_grant");
    const metaRows = await getAll(STORES.META);
    const meta = {};
    metaRows.forEach((m) => { meta[m.key] = m.value; });
    const priorityCounts = { P0: 0, P1: 0, P2: 0, P3: 0, P4: 0 };
    pending.forEach((p) => {
      if (priorityCounts[p.priority] !== undefined) priorityCounts[p.priority] += 1;
    });
    return {
      pendingCount: pending.length,
      priorityCounts,
      pendingItems: pending,
      patients,
      devices,
      cachedDossierCount: dossiers.length,
      offlineGrant: grant,
      health: health.sort((a, b) => String(b.recorded_at).localeCompare(String(a.recorded_at))),
      emergencies: emergencies.sort((a, b) => String(b.created_at).localeCompare(String(a.created_at))),
      meta,
    };
  }

  global.CalletonOfflineDB = {
    STORES,
    openDb,
    generateUid,
    getAll,
    getOne,
    putOne,
    replaceSnapshot,
    verifyOfflineGrant,
    setOfflineGrantExpiryForTest,
    getAuthorizedOfflineDossier,
    enqueueRecord,
    getPendingQueueSorted,
    markAcknowledged,
    markFailedAttempt,
    clearLocalSyncedAndSynthetic,
    getStats,
  };
})(window);
