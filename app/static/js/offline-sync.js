/**
 * CALLETON Smart Network Monitor, Automatic Reconnection &
 * WINS P0-First Adaptive Synchronization Engine
 */
(function (global) {
  const PING_NORMAL_MS = 10000;
  const PING_RECOVERY_MS = 4500;
  const SLOW_THRESHOLD_MS = 650;
  const UNSTABLE_THRESHOLD_MS = 1800;

  const NETWORK_MESSAGES = {
    SLOW: "Network speed is decreasing. CALLETON is preparing pending information for transmission.",
    UNSTABLE: "Network connection is unstable. Critical information will receive transmission priority.",
    DISCONNECTED: "Internet disconnected. CALLETON is operating offline. New records are being stored locally.",
    BACKEND_DOWN: "Backend server unreachable. New records are being stored locally in IndexedDB.",
    RECONNECTING: "Network connection detected. Reconnecting to CALLETON server...",
    RESTORED: "Internet connection restored. WINS synchronization is starting.",
    SYNC_DONE: "Pending information synchronized successfully.",
  };

  let _condition = navigator.onLine ? "CONNECTED" : "DISCONNECTED";
  let _lastAlertCondition = null;
  let _latencyMs = null;
  let _lastConnectedAt = null;
  let _lastReconnectionAt = null;
  let _failedRequests = 0;
  let _syncInProgress = false;
  let _probeTimer = null;
  let _listeners = [];
  let _deferredInstallPrompt = null;

  function _readSimOverride() {
    try {
      const raw = global.sessionStorage.getItem("calleton_net_sim");
      return raw ? JSON.parse(raw) : { mode: "live", step: 0 };
    } catch (_) {
      return { mode: "live", step: 0 };
    }
  }

  function _writeSimOverride(obj) {
    try {
      global.sessionStorage.setItem("calleton_net_sim", JSON.stringify(obj));
    } catch (_) {}
  }

  function _loadNotifications() {
    try {
      const raw = global.localStorage.getItem("calleton_net_notifs");
      return raw ? JSON.parse(raw) : [];
    } catch (_) {
      return [];
    }
  }

  function _saveNotification(category, message, conditionTag) {
    const list = _loadNotifications();
    const item = {
      id: Date.now().toString(36),
      category,
      condition: conditionTag,
      message,
      timestamp: new Date().toISOString(),
    };
    list.unshift(item);
    try {
      global.localStorage.setItem("calleton_net_notifs", JSON.stringify(list.slice(0, 20)));
    } catch (_) {}
    _renderToastNotification(message, conditionTag);
    return item;
  }

  function _renderToastNotification(message, conditionTag) {
    const banner = document.getElementById("globalNetworkToastBanner");
    const txt = document.getElementById("globalNetworkToastText");
    const timeEl = document.getElementById("globalNetworkToastTime");
    if (banner && txt) {
      let alertCls = "alert-info border-info";
      if (conditionTag === "DISCONNECTED" || conditionTag === "BACKEND_DOWN") alertCls = "alert-danger border-danger";
      else if (conditionTag === "SLOW" || conditionTag === "UNSTABLE") alertCls = "alert-warning border-warning";
      else if (conditionTag === "RESTORED" || conditionTag === "SYNC_DONE") alertCls = "alert-success border-success";
      banner.className = `alert ${alertCls} py-2 mb-3 small`;
      txt.textContent = message;
      if (timeEl) timeEl.textContent = new Date().toLocaleTimeString();
      banner.classList.remove("d-none");
    }
    _renderConnectionHistoryUI();
  }

  function _renderConnectionHistoryUI() {
    const listEl = document.getElementById("dashNetHistoryList");
    if (!listEl) return;
    const logs = _loadNotifications();
    if (!logs.length) {
      listEl.innerHTML = `<div class="text-muted small">No network transitions recorded yet.</div>`;
      return;
    }
    listEl.innerHTML = logs.slice(0, 6).map((item) => `
      <div class="border-bottom py-1 d-flex justify-content-between gap-2 small">
        <span><span class="badge bg-secondary me-1">${item.condition}</span> ${item.message}</span>
        <span class="text-muted text-nowrap">${new Date(item.timestamp).toLocaleTimeString()}</span>
      </div>
    `).join("");
  }

  function _emitTransitionNotification(newCond, useBrowserNotif = true) {
    if (newCond === _lastAlertCondition) return;
    _lastAlertCondition = newCond;

    if (newCond === "SLOW") {
      _saveNotification("network", NETWORK_MESSAGES.SLOW, "SLOW");
      if (useBrowserNotif) triggerLocalBrowserNotification("CALLETON Network Warning", NETWORK_MESSAGES.SLOW);
    } else if (newCond === "UNSTABLE") {
      _saveNotification("network", NETWORK_MESSAGES.UNSTABLE, "UNSTABLE");
      if (useBrowserNotif) triggerLocalBrowserNotification("CALLETON Network Unstable", NETWORK_MESSAGES.UNSTABLE);
    } else if (newCond === "DISCONNECTED") {
      const msg = !navigator.onLine ? NETWORK_MESSAGES.DISCONNECTED : NETWORK_MESSAGES.BACKEND_DOWN;
      _saveNotification("network", msg, !navigator.onLine ? "DISCONNECTED" : "BACKEND_DOWN");
      if (useBrowserNotif) triggerLocalBrowserNotification("CALLETON Offline Mode", msg);
    } else if (newCond === "RECONNECTING") {
      _saveNotification("network", NETWORK_MESSAGES.RECONNECTING, "RECONNECTING");
    }
  }

  function notifyListeners(extra = {}) {
    const state = getNetworkState();
    _listeners.forEach((fn) => {
      try {
        fn({ ...state, ...extra });
      } catch (_) {}
    });
  }

  function getNetworkState() {
    return {
      condition: _condition,
      reachable: !["DISCONNECTED", "RECONNECTING"].includes(_condition),
      navigatorOnline: navigator.onLine,
      latencyMs: _latencyMs,
      lastConnectedAt: _lastConnectedAt,
      lastReconnectionAt: _lastReconnectionAt,
      failedRequests: _failedRequests,
      syncInProgress: _syncInProgress,
      notifications: _loadNotifications(),
      simulationMode: _readSimOverride().mode,
    };
  }

  function setSimulatedNetworkMode(mode) {
    _writeSimOverride({ mode: mode || "live", step: 0 });
    return checkServerReachability();
  }

  async function checkServerReachability() {
    const sim = _readSimOverride();
    const prevCondition = _condition;

    // Explicit offline/simulated conditions from /testing
    if (sim.mode === "disconnected" || !navigator.onLine) {
      _failedRequests += 1;
      _condition = "DISCONNECTED";
      _latencyMs = null;
      _emitTransitionNotification("DISCONNECTED");
      await updateGlobalBadges();
      notifyListeners();
      _scheduleNextProbe(PING_RECOVERY_MS);
      return false;
    }

    if (sim.mode === "slow") {
      _latencyMs = 980;
      _failedRequests = 0;
      _condition = "SLOW";
      _lastConnectedAt = new Date().toISOString();
      _emitTransitionNotification("SLOW");
      await updateGlobalBadges();
      notifyListeners();
      _scheduleNextProbe(PING_NORMAL_MS);
      return true;
    }

    if (sim.mode === "increasing_latency") {
      const nextStep = (sim.step || 0) + 1;
      _writeSimOverride({ mode: "increasing_latency", step: nextStep });
      _latencyMs = 450 + nextStep * 320;
      _condition = _latencyMs >= UNSTABLE_THRESHOLD_MS ? "UNSTABLE" : (_latencyMs >= SLOW_THRESHOLD_MS ? "SLOW" : "CONNECTED");
      _lastConnectedAt = new Date().toISOString();
      if (_condition === "SLOW" || _condition === "UNSTABLE") _emitTransitionNotification(_condition);
      await updateGlobalBadges();
      notifyListeners();
      _scheduleNextProbe(PING_RECOVERY_MS);
      return true;
    }

    if (sim.mode === "unstable") {
      _latencyMs = 2150;
      _failedRequests += 1;
      _condition = "UNSTABLE";
      _emitTransitionNotification("UNSTABLE");
      await updateGlobalBadges();
      notifyListeners();
      _scheduleNextProbe(PING_RECOVERY_MS);
      return true;
    }

    // Live HTTP health-check probe measuring actual server reachability & RTT
    if (prevCondition === "DISCONNECTED") {
      _condition = "RECONNECTING";
      _emitTransitionNotification("RECONNECTING", false);
      await updateGlobalBadges();
      notifyListeners();
    }

    const t0 = performance.now();
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 3500);

    try {
      const res = await fetch(`/api/offline/ping?t=${Date.now()}`, {
        method: "GET",
        cache: "no-store",
        credentials: "same-origin",
        signal: ctrl.signal,
      });
      clearTimeout(timer);
      const rtt = Math.round(performance.now() - t0);

      if (res.ok) {
        const data = await res.json();
        if (data && data.online) {
          _latencyMs = rtt;
          _lastConnectedAt = new Date().toISOString();

          const wasDisconnected = prevCondition === "DISCONNECTED" || _condition === "RECONNECTING" || sim.mode === "restored";
          if (sim.mode === "restored") {
            _writeSimOverride({ mode: "live", step: 0 });
          }

          if (rtt >= UNSTABLE_THRESHOLD_MS || _failedRequests >= 2) {
            _condition = "UNSTABLE";
            _failedRequests = Math.max(0, _failedRequests - 1);
            _emitTransitionNotification("UNSTABLE");
          } else if (rtt >= SLOW_THRESHOLD_MS) {
            _condition = "SLOW";
            _failedRequests = 0;
            _emitTransitionNotification("SLOW");
          } else {
            _condition = "CONNECTED";
            _failedRequests = 0;
            _lastAlertCondition = "CONNECTED";
          }

          if (wasDisconnected) {
            _lastReconnectionAt = new Date().toISOString();
            _saveNotification("reconnection", NETWORK_MESSAGES.RESTORED, "RESTORED");
            triggerLocalBrowserNotification("CALLETON Connected", NETWORK_MESSAGES.RESTORED);
            await updateGlobalBadges();
            notifyListeners({ reconnected: true });
            // Automatically synchronize pending WINS records on reconnection
            await syncPendingQueue();
          } else {
            await updateGlobalBadges();
            notifyListeners();
          }
          _scheduleNextProbe(_condition === "CONNECTED" ? PING_NORMAL_MS : PING_RECOVERY_MS);
          return true;
        }
      }
      throw new Error(`HTTP ${res.status}`);
    } catch (_) {
      clearTimeout(timer);
      _failedRequests += 1;
      _latencyMs = null;
      _condition = "DISCONNECTED";
      _emitTransitionNotification("DISCONNECTED");
      await updateGlobalBadges();
      notifyListeners();
      _scheduleNextProbe(PING_RECOVERY_MS);
      return false;
    }
  }

  function _scheduleNextProbe(delayMs) {
    if (_probeTimer) clearTimeout(_probeTimer);
    _probeTimer = setTimeout(() => {
      if (document.visibilityState !== "hidden") {
        checkServerReachability();
      } else {
        _scheduleNextProbe(PING_NORMAL_MS);
      }
    }, delayMs);
  }

  async function bootstrapFromServer() {
    if (!(await checkServerReachability())) return { ok: false, reason: "offline" };
    try {
      const res = await fetch("/api/offline/bootstrap", {
        credentials: "same-origin",
        cache: "no-store",
      });
      if (!res.ok) return { ok: false, status: res.status };
      const data = await res.json();
      await global.CalletonOfflineDB.replaceSnapshot(
        data.patients,
        data.devices,
        data.latest_vitals,
        data.recent_emergencies,
        data.dossiers,
        data.offline_grant
      );
      await global.CalletonOfflineDB.putOne(global.CalletonOfflineDB.STORES.META, {
        key: "user_info",
        value: data.user,
      });
      await updateGlobalBadges();
      notifyListeners({ bootstrapped: true });
      return { ok: true, data };
    } catch (err) {
      return { ok: false, reason: err.message };
    }
  }

  /**
   * WINS Priority-Ordered Adaptive Synchronization:
   * - P0 transferred first, then P1 -> P4
   * - Adapts batch size down when SLOW or UNSTABLE
   * - Removes pending items from IndexedDB ONLY after confirmed server ACK
   */
  async function syncPendingQueue() {
    if (_syncInProgress) return { synced: 0, reason: "already_syncing" };
    if (_condition === "DISCONNECTED" || !navigator.onLine || _readSimOverride().mode === "disconnected") {
      return { synced: 0, offline: true, reason: "Disconnected from CALLETON server." };
    }

    const pendingInitial = await global.CalletonOfflineDB.getPendingQueueSorted();
    if (!pendingInitial.length) {
      return { synced: 0, duplicatesBlocked: 0, failed: 0, syncedLog: [] };
    }

    _syncInProgress = true;
    const preSyncCondition = _condition;
    _condition = "SYNCHRONIZING";
    await updateGlobalBadges();
    notifyListeners();

    let totalAcked = 0;
    let totalDups = 0;
    let totalFailed = 0;
    const syncedLog = [];

    try {
      while (true) {
        const pending = await global.CalletonOfflineDB.getPendingQueueSorted();
        if (!pending.length) break;

        // Adapt batch size based on observed network stability/latency
        const adaptiveBatchSize = (preSyncCondition === "SLOW" || preSyncCondition === "UNSTABLE") ? 2 : 5;
        const p0Items = pending.filter((x) => x.priority === "P0");
        const batch = (p0Items.length ? p0Items : pending).slice(0, adaptiveBatchSize);

        try {
          const res = await fetch("/api/offline/sync", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            credentials: "same-origin",
            body: JSON.stringify({
              batch,
              network_condition: preSyncCondition,
              latency_ms: _latencyMs,
            }),
          });

          if (!res.ok) {
            const errText = res.status === 401
              ? "Sign in required on server to finalize sync."
              : `HTTP ${res.status} during sync`;
            for (const item of batch) {
              await global.CalletonOfflineDB.markFailedAttempt(item.record_uid, errText);
              totalFailed += 1;
            }
            break;
          }

          const body = await res.json();
          const acks = Array.isArray(body.acks) ? body.acks : [];
          for (const item of batch) {
            const ack = acks.find((a) => a.record_uid === item.record_uid);
            if (ack && (ack.status === "acknowledged" || ack.status === "duplicate")) {
              await global.CalletonOfflineDB.markAcknowledged(
                item.record_uid,
                ack.acknowledged_at || body.server_time,
                ack.status === "duplicate"
              );
              if (ack.status === "duplicate") totalDups += 1;
              else totalAcked += 1;
              syncedLog.push({ record_uid: item.record_uid, priority: item.priority, status: ack.status });
            } else {
              await global.CalletonOfflineDB.markFailedAttempt(
                item.record_uid,
                (ack && ack.reason) || "No server ACK returned"
              );
              totalFailed += 1;
            }
          }
        } catch (netErr) {
          for (const item of batch) {
            await global.CalletonOfflineDB.markFailedAttempt(item.record_uid, netErr.message || "Network dropped");
            totalFailed += 1;
          }
          _condition = "DISCONNECTED";
          _failedRequests += 1;
          _emitTransitionNotification("DISCONNECTED");
          break;
        }
      }

      if (totalAcked > 0 || totalDups > 0) {
        await global.CalletonOfflineDB.putOne(global.CalletonOfflineDB.STORES.META, {
          key: "last_sync_at",
          value: new Date().toISOString(),
        });
        await global.CalletonOfflineDB.putOne(global.CalletonOfflineDB.STORES.META, {
          key: "last_sync_summary",
          value: `${totalAcked} ACKed, ${totalDups} duplicate(s) blocked`,
        });
        const remaining = await global.CalletonOfflineDB.getPendingQueueSorted();
        if (!remaining.length) {
          _saveNotification("sync", NETWORK_MESSAGES.SYNC_DONE, "SYNC_DONE");
        }
      }
    } finally {
      _syncInProgress = false;
      if (_condition === "SYNCHRONIZING") {
        _condition = preSyncCondition === "SYNCHRONIZING" ? "CONNECTED" : preSyncCondition;
      }
      await updateGlobalBadges();
      notifyListeners({ syncCompleted: true, totalAcked, totalDups, totalFailed, syncedLog });
    }
    return { synced: totalAcked, duplicatesBlocked: totalDups, failed: totalFailed, syncedLog };
  }

  async function triggerLocalBrowserNotification(title, body) {
    if (!("Notification" in global)) return false;
    let perm = global.Notification.permission;
    if (perm !== "granted") return false;
    try {
      if ("serviceWorker" in navigator) {
        const reg = await navigator.serviceWorker.getRegistration();
        if (reg && reg.showNotification) {
          await reg.showNotification(title, {
            body,
            icon: "/static/images/icon-192.png",
            badge: "/static/images/icon-192.png",
            tag: "calleton-alert",
          });
          return true;
        }
      }
      new global.Notification(title, { body, icon: "/static/images/icon-192.png" });
      return true;
    } catch (_) {
      return false;
    }
  }

  async function requestNotificationPermission() {
    if (!("Notification" in global)) return false;
    if (global.Notification.permission === "granted") return true;
    try {
      const res = await global.Notification.requestPermission();
      return res === "granted";
    } catch (_) {
      return false;
    }
  }

  async function triggerOfflineEmergency({ patient_id, device_uid = "PHONE-PWA", message, is_synthetic = true }) {
    const res = await global.CalletonOfflineDB.enqueueRecord({
      priority: "P0",
      record_type: "emergency_alert",
      patient_id,
      device_uid,
      is_synthetic,
      payload: {
        alert_type: "offline_p0_emergency",
        message: message || "[TEST] Local P0 Emergency triggered offline",
        reason: "Saved locally in IndexedDB; caregiver/doctor NOT notified remotely while offline.",
      },
    });

    await updateGlobalBadges();
    showEmergencyBanner(
      `LOCAL P0 EMERGENCY SAVED (${res.queued.record_uid}): Caregiver/doctor has NOT been remotely notified while offline. Queued in WINS P0 for automatic delivery when connection returns.`
    );
    await triggerLocalBrowserNotification(
      "CALLETON LOCAL EMERGENCY (P0)",
      `Saved locally (${res.queued.record_uid}). Remote delivery pending server connection.`
    );

    if (_condition !== "DISCONNECTED" && _condition !== "RECONNECTING") {
      await syncPendingQueue();
    } else if ("serviceWorker" in navigator && "SyncManager" in global) {
      try {
        const reg = await navigator.serviceWorker.ready;
        await reg.sync.register("calleton-wins-sync");
      } catch (_) {}
    }
    notifyListeners({ emergencyTriggered: res.queued });
    return res.queued;
  }

  function showEmergencyBanner(msg) {
    const el = document.getElementById("globalOfflineEmergencyBanner");
    const txt = document.getElementById("globalOfflineEmergencyText");
    if (el && txt) {
      txt.textContent = msg;
      el.classList.remove("d-none");
    }
  }

  async function updateGlobalBadges() {
    let stats = { pendingCount: 0, priorityCounts: { P0: 0 } };
    try {
      if (global.CalletonOfflineDB) {
        stats = await global.CalletonOfflineDB.getStats();
      }
    } catch (_) {}

    const statusBadge = document.getElementById("globalConnectivityBadge");
    const pendingBadge = document.getElementById("globalPendingSyncBadge");
    const offlineBanner = document.getElementById("globalOfflineStatusBanner");

    const badgeConfig = {
      CONNECTED: { cls: "badge badge-live px-2 py-1", icon: "fa-wifi", label: _latencyMs ? `CONNECTED (${_latencyMs}ms)` : "CONNECTED" },
      SLOW: { cls: "badge bg-warning text-dark px-2 py-1", icon: "fa-gauge", label: `SLOW (${_latencyMs || "--"}ms)` },
      UNSTABLE: { cls: "badge bg-warning text-dark px-2 py-1", icon: "fa-signal", label: "UNSTABLE" },
      DISCONNECTED: { cls: "badge bg-danger px-2 py-1", icon: "fa-plane-slash", label: "DISCONNECTED" },
      RECONNECTING: { cls: "badge bg-info text-dark px-2 py-1", icon: "fa-rotate fa-spin", label: "RECONNECTING" },
      SYNCHRONIZING: { cls: "badge bg-info text-dark px-2 py-1", icon: "fa-cloud-arrow-up", label: "SYNCHRONIZING" },
    }[_condition] || { cls: "badge bg-secondary px-2 py-1", icon: "fa-circle", label: _condition };

    if (statusBadge) {
      statusBadge.className = badgeConfig.cls;
      statusBadge.innerHTML = `<i class="fa-solid ${badgeConfig.icon} me-1"></i>${badgeConfig.label}`;
    }

    if (pendingBadge) {
      if (stats.pendingCount > 0) {
        pendingBadge.classList.remove("d-none");
        pendingBadge.textContent = `Pending Sync: ${stats.pendingCount}`;
        pendingBadge.className = stats.priorityCounts.P0 > 0
          ? "badge bg-danger px-2 py-1 text-decoration-none"
          : "badge bg-warning text-dark px-2 py-1 text-decoration-none";
      } else {
        pendingBadge.classList.add("d-none");
      }
    }

    if (offlineBanner) {
      if (_condition === "DISCONNECTED" || stats.pendingCount > 0) {
        offlineBanner.classList.remove("d-none");
        const modeText = _condition === "DISCONNECTED"
          ? `${NETWORK_MESSAGES.DISCONNECTED} (${stats.pendingCount} pending local record(s)).`
          : `Network ${_condition} — ${stats.pendingCount} offline record(s) queued for WINS P0-first synchronization.`;
        const msgEl = document.getElementById("globalOfflineBannerText");
        if (msgEl) msgEl.textContent = modeText;
      } else {
        offlineBanner.classList.add("d-none");
      }
    }

    // Update Dashboard live network card if present
    const dashCond = document.getElementById("dashNetCondition");
    if (dashCond) {
      dashCond.textContent = _condition;
      dashCond.className = "fw-bold " + (_condition === "CONNECTED" ? "text-success" : (_condition === "DISCONNECTED" ? "text-danger" : "text-warning"));
      const setEl = (id, v) => { const e = document.getElementById(id); if (e) e.textContent = v; };
      setEl("dashNetInternetState", navigator.onLine ? "Internet Online" : "Internet Disconnected");
      setEl("dashNetBackendState", !["DISCONNECTED", "RECONNECTING"].includes(_condition) ? "Server Reachable" : "Server Unavailable");
      setEl("dashNetLatency", _latencyMs !== null ? `${_latencyMs} ms` : "Offline");
      setEl("dashNetLastOk", _lastConnectedAt ? new Date(_lastConnectedAt).toLocaleTimeString() : "--");
      setEl("dashNetReconnected", _lastReconnectionAt ? new Date(_lastReconnectionAt).toLocaleTimeString() : "None");
      setEl("dashNetPendingCount", String(stats.pendingCount || 0));
      setEl("dashNetSyncStatus", _syncInProgress ? "SYNCHRONIZING" : (stats.pendingCount > 0 ? `${stats.pendingCount} Pending` : "Synchronized"));
    }
    _renderConnectionHistoryUI();
  }

  function initPWA() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/service-worker.js", { scope: "/" }).catch(() => {});
      navigator.serviceWorker.addEventListener("message", (evt) => {
        if (evt.data && evt.data.type === "TRIGGER_WINS_SYNC") syncPendingQueue();
      });
    }

    global.addEventListener("beforeinstallprompt", (e) => {
      e.preventDefault();
      _deferredInstallPrompt = e;
      const installBtn = document.getElementById("pwaInstallBtn");
      if (installBtn) installBtn.classList.remove("d-none");
    });

    document.getElementById("pwaInstallBtn")?.addEventListener("click", async () => {
      if (!_deferredInstallPrompt) return;
      _deferredInstallPrompt.prompt();
      await _deferredInstallPrompt.userChoice;
      _deferredInstallPrompt = null;
    });

    const notifBtn = document.getElementById("globalEnableNotifBtn");
    if (notifBtn && "Notification" in global && global.Notification.permission === "default") {
      notifBtn.classList.remove("d-none");
      notifBtn.addEventListener("click", async () => {
        const granted = await requestNotificationPermission();
        if (granted) {
          notifBtn.classList.add("d-none");
          triggerLocalBrowserNotification("CALLETON Notifications Enabled", "You will receive offline & critical alerts here.");
        }
      });
    }

    document.getElementById("globalSyncNowBtn")?.addEventListener("click", async () => {
      await syncPendingQueue();
    });

    global.addEventListener("online", async () => {
      _condition = "RECONNECTING";
      _emitTransitionNotification("RECONNECTING", false);
      await updateGlobalBadges();
      await checkServerReachability();
    });

    global.addEventListener("offline", async () => {
      _condition = "DISCONNECTED";
      _latencyMs = null;
      _emitTransitionNotification("DISCONNECTED");
      await updateGlobalBadges();
      notifyListeners();
    });

    document.addEventListener("visibilitychange", async () => {
      if (document.visibilityState === "visible") {
        await checkServerReachability();
      }
    });

    checkServerReachability().then(async (up) => {
      if (up) {
        await bootstrapFromServer();
        await syncPendingQueue();
      } else {
        await updateGlobalBadges();
      }
    });
  }

  document.addEventListener("DOMContentLoaded", initPWA);

  global.CalletonOfflineSync = {
    NETWORK_MESSAGES,
    isServerReachable: () => !["DISCONNECTED", "RECONNECTING"].includes(_condition),
    getNetworkState,
    setSimulatedNetworkMode,
    lastProbeAt: () => _lastConnectedAt,
    checkServerReachability,
    bootstrapFromServer,
    syncPendingQueue,
    triggerOfflineEmergency,
    triggerLocalBrowserNotification,
    requestNotificationPermission,
    updateGlobalBadges,
    onStatusChange: (fn) => _listeners.push(fn),
  };
})(window);
