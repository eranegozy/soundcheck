(function () {
  const loadingEl = document.getElementById("page-loading");
  const contentEl = document.getElementById("item-content");

  if (!contentEl) {
    return;
  }

  const itemId = contentEl.dataset.itemId;

  function hideLoading() {
    if (loadingEl) {
      loadingEl.hidden = true;
    }
  }

  function showMessage(message) {
    hideLoading();
    contentEl.innerHTML = "";
    const para = document.createElement("p");
    para.className = "message message-error";
    para.textContent = message;
    contentEl.appendChild(para);
    contentEl.hidden = false;
  }

  function updateTitle() {
    const title = contentEl.querySelector(".item-title");
    if (title) {
      document.title = `${title.textContent.trim()} — Soundcheck`;
    }
  }

  async function load() {
    let response;
    try {
      response = await fetch(
        `/items/${encodeURIComponent(itemId)}/fragment`,
        { headers: { Accept: "text/html" } }
      );
    } catch (err) {
      showMessage(`Could not load item: ${err.message}`);
      return;
    }

    if (response.status === 401) {
      // Login expired: reloading the page goes through MIT login.
      window.location.reload();
      return;
    }
    if (response.status === 404) {
      showMessage("Item not found.");
      return;
    }
    if (!response.ok) {
      showMessage(`Could not load item (HTTP ${response.status}).`);
      return;
    }

    const html = await response.text();
    hideLoading();
    contentEl.innerHTML = html;
    contentEl.hidden = false;

    updateTitle();

    if (typeof window.initInventoryReturn === "function") {
      window.initInventoryReturn();
    }
    if (typeof window.initItemForms === "function") {
      window.initItemForms();
    }
  }

  load();
})();
