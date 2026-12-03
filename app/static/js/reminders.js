document.addEventListener("DOMContentLoaded", () => {
  const enableNotifBtn = document.getElementById("enableBrowserNotifBtn");
  const notifPermStatus = document.getElementById("browserNotifStatus");

  const updatePermBadge = () => {
    if (!notifPermStatus || !("Notification" in window)) return;
    const perm = Notification.permission;
    notifPermStatus.textContent =
      perm === "granted"
        ? "Browser Notifications: Enabled"
        : perm === "denied"
        ? "Browser Notifications: Blocked in Browser"
        : "Browser Notifications: Not Requested";
  };

  updatePermBadge();

  if (enableNotifBtn && "Notification" in window) {
    enableNotifBtn.addEventListener("click", async () => {
      const perm = await Notification.requestPermission();
      updatePermBadge();
      if (perm === "granted") {
        new Notification("Mobility Assistant – Auto Expo Calleton", {
          body: "Medicine and health reminder notifications are now active.",
        });
      }
    });
  }

  // Poll backend reminder check every 60 seconds when logged into app shell
  const badge = document.getElementById("sidebarUnreadBadge");
  if (badge) {
    const checkReminders = async () => {
      try {
        const res = await fetch("/api/reminders/check", { credentials: "same-origin" });
        if (!res.ok) return;
        const data = await res.json();
        if (typeof data.unread_count === "number") {
          badge.textContent = data.unread_count;
          badge.classList.toggle("d-none", data.unread_count === 0);
        }
        if (
          Array.isArray(data.due_reminders) &&
          data.due_reminders.length > 0 &&
          "Notification" in window &&
          Notification.permission === "granted"
        ) {
          const first = data.due_reminders[0];
          const seenKey = `reminded_${first.id}_${first.status}`;
          if (!sessionStorage.getItem(seenKey)) {
            sessionStorage.setItem(seenKey, "1");
            new Notification(`Medicine Due: ${first.medicine_name}`, {
              body: `${first.dosage} — ${first.food_instructions || "Follow instructions"}`,
            });
          }
        }
      } catch (err) {
        // Silent background check failure
      }
    };
    setInterval(checkReminders, 60000);
  }
});
