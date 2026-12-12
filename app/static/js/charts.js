if (typeof Chart !== "undefined") {
  Chart.defaults.color = "#cbd5e1";
  Chart.defaults.borderColor = "rgba(148, 163, 184, 0.14)";
}

window.MobilityCharts = {
  renderLineChart(canvasId, labels, datasets, yLabel = "") {
    const el = document.getElementById(canvasId);
    if (!el || typeof Chart === "undefined") return null;
    return new Chart(el, {
      type: "line",
      data: {
        labels: labels || [],
        datasets: datasets.map((ds) => ({
          tension: 0.35,
          fill: ds.fill !== undefined ? ds.fill : true,
          borderWidth: 2.5,
          pointRadius: 3.5,
          pointHoverRadius: 5,
          ...ds,
        })),
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: datasets.length > 1, position: "top" },
        },
        scales: {
          y: {
            beginAtZero: false,
            title: { display: Boolean(yLabel), text: yLabel },
            grid: { color: "rgba(148,163,184,0.12)" },
          },
          x: {
            grid: { display: false },
          },
        },
      },
    });
  },

  renderBarChart(canvasId, labels, label, values, color = "#14b8a6") {
    const el = document.getElementById(canvasId);
    if (!el || typeof Chart === "undefined") return null;
    return new Chart(el, {
      type: "bar",
      data: {
        labels: labels || [],
        datasets: [
          {
            label,
            data: values || [],
            backgroundColor: color,
            borderRadius: 6,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          y: { beginAtZero: true, grid: { color: "rgba(148,163,184,0.12)" } },
          x: { grid: { display: false } },
        },
      },
    });
  },

  renderGroupedBarChart(canvasId, labels, datasets, yLabel = "") {
    const el = document.getElementById(canvasId);
    if (!el || typeof Chart === "undefined") return null;
    return new Chart(el, {
      type: "bar",
      data: {
        labels: labels || [],
        datasets: datasets.map((ds) => ({ borderRadius: 6, ...ds })),
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: true, position: "top" } },
        scales: {
          y: {
            beginAtZero: true,
            title: { display: Boolean(yLabel), text: yLabel },
            grid: { color: "rgba(148,163,184,0.12)" },
          },
          x: { grid: { display: false } },
        },
      },
    });
  },
};
