"use strict";
/* Connection indicator, shared by the landing page and the app. */
function paintStatus(data) {
  const labels = {
    connected: `Connected: ${data.host}`,
    disconnected: "AI model disconnected",
    not_configured: "AI model not configured",
    checking: "Checking connection",
  };
  document.querySelectorAll("[data-conn]").forEach((el) => {
    el.dataset.state = data.state;
    el.title = [data.detail, data.model && `Model: ${data.model}`, "OpenAI-compatible API"].filter(Boolean).join(" | ");
    el.querySelector("span").textContent = labels[data.state] || "Status unknown";
  });
}
async function refreshStatus() {
  try {
    const res = await fetch("/api/status");
    if (!res.ok) throw new Error();
    paintStatus(await res.json());
  } catch {
    paintStatus({ state: "disconnected", detail: "The server could not be reached." });
  }
}
refreshStatus();
setInterval(refreshStatus, 90000);
