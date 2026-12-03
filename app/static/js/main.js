document.addEventListener("DOMContentLoaded", () => {
  // Mobile Sidebar Toggle
  const sidebar = document.getElementById("appSidebar");
  const backdrop = document.getElementById("sidebarBackdrop");
  const toggleBtn = document.getElementById("sidebarToggleBtn");

  if (sidebar && backdrop && toggleBtn) {
    const closeSidebar = () => {
      sidebar.classList.remove("show");
      backdrop.classList.remove("show");
    };
    toggleBtn.addEventListener("click", () => {
      sidebar.classList.toggle("show");
      backdrop.classList.toggle("show");
    });
    backdrop.addEventListener("click", closeSidebar);
  }

  // Show/Hide Password Toggles
  document.querySelectorAll("[data-toggle-password]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.getAttribute("data-toggle-password");
      const input = document.getElementById(targetId);
      if (!input) return;
      const isPassword = input.type === "password";
      input.type = isPassword ? "text" : "password";
      const icon = btn.querySelector("i");
      if (icon) {
        icon.classList.toggle("fa-eye", !isPassword);
        icon.classList.toggle("fa-eye-slash", isPassword);
      }
    });
  });

  // Temperature C / F unit toggle on Health page
  const tempUnitToggle = document.getElementById("tempUnitToggle");
  if (tempUnitToggle) {
    tempUnitToggle.addEventListener("change", () => {
      const useF = tempUnitToggle.checked;
      document.querySelectorAll("[data-temp-c]").forEach((el) => {
        const cVal = parseFloat(el.getAttribute("data-temp-c"));
        if (!isNaN(cVal)) {
          el.textContent = useF
            ? `${((cVal * 9) / 5 + 32).toFixed(1)} °F`
            : `${cVal.toFixed(1)} °C`;
        }
      });
    });
  }
});
