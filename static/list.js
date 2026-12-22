(function () {
  const loadingEl = document.getElementById("page-loading");
  const appEl = document.getElementById("inventory-app");
  const errorEl = document.getElementById("inventory-error");
  const emptyEl = document.getElementById("inventory-empty");
  const listEl = document.getElementById("inventory-list");
  const statusEl = document.getElementById("inventory-status");
  const clearFiltersEl = document.getElementById("inventory-clear-filters");
  const searchEl = document.getElementById("filter-q");
  const categoryEl = document.getElementById("filter-category");
  const locationEl = document.getElementById("filter-location");
  const sortButtons = document.querySelectorAll(".th-sort");

  if (!listEl || !appEl) {
    return;
  }

  let allItems = [];
  const SORT_FIELDS = ["display_name", "category", "location"];
  const RETURN_SEARCH_KEY = "inventoryReturnSearch";
  let sortField = "display_name";
  let sortDesc = false;

  function getViewState() {
    return {
      q: searchEl.value.trim(),
      category: categoryEl.value,
      location: locationEl.value,
      sortField,
      sortDesc,
    };
  }

  function applyViewState(state) {
    searchEl.value = state.q || "";
    if (
      state.category &&
      [...categoryEl.options].some((option) => option.value === state.category)
    ) {
      categoryEl.value = state.category;
    } else {
      categoryEl.value = "";
    }
    if (
      state.location &&
      [...locationEl.options].some((option) => option.value === state.location)
    ) {
      locationEl.value = state.location;
    } else {
      locationEl.value = "";
    }
    if (SORT_FIELDS.includes(state.sortField)) {
      sortField = state.sortField;
    }
    sortDesc = Boolean(state.sortDesc);
  }

  function isDefaultViewState(state) {
    return (
      !state.q &&
      !state.category &&
      !state.location &&
      state.sortField === "display_name" &&
      !state.sortDesc
    );
  }

  function clearFilters() {
    searchEl.value = "";
    categoryEl.value = "";
    locationEl.value = "";
    sortField = "display_name";
    sortDesc = false;
    render();
  }

  function updateClearFiltersButton() {
    if (!clearFiltersEl) {
      return;
    }
    clearFiltersEl.disabled = isDefaultViewState(getViewState());
  }

  function stateToParams(state) {
    const params = new URLSearchParams();
    if (state.q) {
      params.set("q", state.q);
    }
    if (state.category) {
      params.set("category", state.category);
    }
    if (state.location) {
      params.set("location", state.location);
    }
    if (state.sortField !== "display_name") {
      params.set("sort", state.sortField);
    }
    if (state.sortDesc) {
      params.set("desc", "1");
    }
    return params;
  }

  function paramsToState(params) {
    return {
      q: params.get("q") || "",
      category: params.get("category") || "",
      location: params.get("location") || "",
      sortField: params.get("sort") || "display_name",
      sortDesc: params.get("desc") === "1",
    };
  }

  function syncUrl() {
    const params = stateToParams(getViewState());
    const search = params.toString();
    const url = search ? `${location.pathname}?${search}` : location.pathname;
    history.replaceState(null, "", url);
  }

  function saveReturnSearch() {
    sessionStorage.setItem(RETURN_SEARCH_KEY, location.search);
  }

  function readInitialState() {
    if (!location.search) {
      return null;
    }
    return paramsToState(new URLSearchParams(location.search));
  }

  function distinct(field) {
    return [...new Set(allItems.map((item) => item[field]))].sort((a, b) =>
      a.localeCompare(b)
    );
  }

  function fillSelect(select, values, placeholder) {
    select.appendChild(new Option(placeholder, ""));
    for (const value of values) {
      select.appendChild(new Option(value, value));
    }
  }

  function matchesSearch(item, query) {
    if (!query) {
      return true;
    }
    const haystack =
      `${item.display_name} ${item.brand} ${item.model} ${item.category}`.toLowerCase();
    return haystack.includes(query);
  }

  function filterItems() {
    const category = categoryEl.value;
    const location = locationEl.value;
    const query = searchEl.value.trim().toLowerCase();

    return allItems.filter((item) => {
      if (category && item.category !== category) {
        return false;
      }
      if (location && item.location !== location) {
        return false;
      }
      return matchesSearch(item, query);
    });
  }

  function sortItems(items) {
    const field = SORT_FIELDS.includes(sortField) ? sortField : "display_name";
    const sorted = [...items];
    sorted.sort((a, b) => {
      const cmp = String(a[field]).localeCompare(String(b[field]), undefined, {
        sensitivity: "base",
      });
      return sortDesc ? -cmp : cmp;
    });
    return sorted;
  }

  function updateSortIndicators() {
    sortButtons.forEach((button) => {
      const field = button.dataset.sort;
      const indicator = button.querySelector(".sort-indicator");
      const active = field === sortField;
      button.classList.toggle("th-sort--active", active);
      if (!indicator) {
        return;
      }
      if (!active) {
        indicator.textContent = "";
        return;
      }
      indicator.textContent = sortDesc ? " ↓" : " ↑";
    });
  }

  function createBadge(text, className) {
    const badge = document.createElement("span");
    badge.className = `badge ${className}`;
    badge.textContent = text;
    return badge;
  }

  function createBadges(item) {
    const badges = document.createElement("div");
    badges.className = "badge-row";

    const custodyClass = item.is_past_due
      ? "badge-custody badge-custody-checked_out badge-past-due"
      : `badge-custody badge-custody-${item.custody}`;
    badges.appendChild(createBadge(item.custody_label, custodyClass));

    if (item.condition && item.condition !== "ok") {
      badges.appendChild(
        createBadge(
          item.condition_label,
          `badge-condition badge-condition-${item.condition}`
        )
      );
    }
    if (item.has_reservation) {
      badges.appendChild(createBadge("Reserved", "badge-reserved"));
    }
    return badges;
  }

  function createItemRow(item) {
    const row = document.createElement("tr");
    row.className = "inventory-row";
    row.tabIndex = 0;
    row.addEventListener("click", () => {
      saveReturnSearch();
      window.location.href = item.item_url;
    });
    row.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        saveReturnSearch();
        window.location.href = item.item_url;
      }
    });

    const itemCell = document.createElement("td");
    itemCell.className = "inventory-cell-item";

    const itemInner = document.createElement("div");
    itemInner.className = "inventory-item-inner";

    const thumbWrap = document.createElement("div");
    thumbWrap.className = "inventory-thumb-wrap";

    const img = document.createElement("img");
    img.className = "inventory-thumb";
    img.loading = "lazy";
    img.src = item.image_url;
    img.alt = item.display_name;
    thumbWrap.appendChild(img);

    const textCol = document.createElement("div");
    textCol.className = "inventory-item-text";

    const name = document.createElement("span");
    name.className = "inventory-name";
    name.textContent = item.display_name;

    const meta = document.createElement("span");
    meta.className = "inventory-row-meta";
    meta.textContent = `${item.category} · ${item.location}`;

    textCol.append(name, createBadges(item), meta);
    itemInner.append(thumbWrap, textCol);
    itemCell.appendChild(itemInner);

    const categoryCell = document.createElement("td");
    categoryCell.className = "inventory-cell-category";
    categoryCell.textContent = item.category;

    const locationCell = document.createElement("td");
    locationCell.className = "inventory-cell-location";
    locationCell.textContent = item.location;

    row.append(itemCell, categoryCell, locationCell);
    return row;
  }

  function updateStatus(shown, total) {
    if (shown === total) {
      statusEl.textContent = `${total} item${total === 1 ? "" : "s"}`;
    } else {
      statusEl.textContent = `Showing ${shown} of ${total} items`;
    }
  }

  function createEmptyRow() {
    const row = document.createElement("tr");
    row.className = "inventory-empty-row";

    const cell = document.createElement("td");
    cell.colSpan = 3;
    cell.className = "inventory-empty-cell";
    cell.textContent = "No items match your filters.";
    row.appendChild(cell);
    return row;
  }

  function render() {
    const filtered = sortItems(filterItems());
    if (filtered.length === 0) {
      listEl.replaceChildren(createEmptyRow());
    } else {
      listEl.replaceChildren(...filtered.map(createItemRow));
    }
    updateStatus(filtered.length, allItems.length);
    updateSortIndicators();
    updateClearFiltersButton();
    syncUrl();
  }

  function handleSortClick(field) {
    if (sortField === field) {
      sortDesc = !sortDesc;
    } else {
      sortField = field;
      sortDesc = false;
    }
    render();
  }

  function init() {
    fillSelect(categoryEl, distinct("category"), "All");
    fillSelect(locationEl, distinct("location"), "All");

    const initialState = readInitialState();
    if (initialState) {
      applyViewState(initialState);
      sessionStorage.removeItem(RETURN_SEARCH_KEY);
    }

    searchEl.addEventListener("input", render);
    categoryEl.addEventListener("change", render);
    locationEl.addEventListener("change", render);

    sortButtons.forEach((button) => {
      button.addEventListener("click", () => {
        handleSortClick(button.dataset.sort);
      });
    });

    if (clearFiltersEl) {
      clearFiltersEl.addEventListener("click", clearFilters);
    }

    render();
  }

  function hideLoading() {
    if (loadingEl) {
      loadingEl.hidden = true;
    }
  }

  function showError(message) {
    hideLoading();
    if (errorEl) {
      errorEl.textContent = message;
      errorEl.hidden = false;
    }
  }

  async function load() {
    let payload;
    try {
      const response = await fetch("/api/inventory", {
        headers: { Accept: "application/json" },
      });
      if (response.status === 401) {
        // Login expired: reloading the page goes through MIT login.
        window.location.reload();
        return;
      }
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      payload = await response.json();
    } catch (err) {
      showError(`Could not load inventory: ${err.message}`);
      return;
    }

    const adminMenu = document.getElementById("admin-menu");
    if (adminMenu) {
      adminMenu.hidden = !payload.is_admin;
    }

    if (payload.error) {
      showError(payload.error);
      return;
    }

    allItems = payload.items || [];
    hideLoading();

    if (allItems.length === 0) {
      if (emptyEl) {
        emptyEl.hidden = false;
      }
      return;
    }

    appEl.hidden = false;
    init();
  }

  load();
})();
