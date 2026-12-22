const form = document.getElementById("refresh-inventory-form");
const overlay = document.getElementById("refresh-overlay");
const statusEl = document.getElementById("refresh-status");
const progressEl = document.getElementById("refresh-progress");
const actionsEl = document.getElementById("refresh-actions");
const closeBtn = document.getElementById("refresh-close");

if (form && overlay) {
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    runRefresh(form.action);
  });
}

if (closeBtn) {
  closeBtn.addEventListener("click", () => {
    overlay.hidden = true;
  });
}

async function runRefresh(url) {
  openOverlay();

  let response;
  try {
    response = await fetch(url, {
      method: "POST",
      headers: { Accept: "application/x-ndjson" },
    });
  } catch (err) {
    fail(`Network error: ${err.message}`);
    return;
  }

  if (response.status === 401) {
    // Login expired: reloading the page goes through MIT login.
    window.location.reload();
    return;
  }
  if (!response.ok || !response.body) {
    fail(`Request failed (HTTP ${response.status}).`);
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) {
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? "";
      for (const line of lines) {
        if (line.trim()) {
          handleEvent(JSON.parse(line));
        }
      }
    }
    if (buffer.trim()) {
      handleEvent(JSON.parse(buffer));
    }
  } catch (err) {
    fail(`Stream error: ${err.message}`);
  }
}

function handleEvent(event) {
  switch (event.phase) {
    case "listing":
      progressEl.removeAttribute("value");
      statusEl.textContent =
        event.total > 0
          ? `Found ${event.total} image${event.total === 1 ? "" : "s"}…`
          : "No images to sync…";
      break;
    case "image": {
      const pct = event.total ? Math.round((event.current / event.total) * 100) : 0;
      progressEl.value = pct;
      statusEl.textContent = `Syncing images ${event.current}/${event.total} — ${event.action} ${event.name}`;
      break;
    }
    case "cleanup":
      statusEl.textContent = `Removed ${event.deleted} orphaned image${event.deleted === 1 ? "" : "s"}…`;
      break;
    case "sheets":
      progressEl.removeAttribute("value");
      statusEl.textContent = "Reloading inventory and transactions…";
      break;
    case "done":
      progressEl.value = 100;
      statusEl.textContent = `Done — ${event.uploaded} updated, ${event.skipped} unchanged, ${event.deleted} removed. Reloading…`;
      setTimeout(() => window.location.reload(), 900);
      break;
    case "error":
      fail(event.message || "Refresh failed.");
      break;
    default:
      break;
  }
}

function openOverlay() {
  const menu = document.querySelector(".admin-menu");
  if (menu) {
    menu.removeAttribute("open");
  }
  statusEl.textContent = "Starting…";
  progressEl.value = 0;
  actionsEl.hidden = true;
  overlay.hidden = false;
}

function fail(message) {
  progressEl.removeAttribute("value");
  progressEl.value = 0;
  statusEl.textContent = message;
  actionsEl.hidden = false;
}
