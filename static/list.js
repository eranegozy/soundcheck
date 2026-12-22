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
  const statusFilterEl = document.getElementById("filter-status");
  const sortButtons = document.querySelectorAll(".th-sort");

  if (!listEl || !appEl) {
    return;
  }

  let allItems = [];
  let userKerberos = "";
  const SORT_FIELDS = [
    "display_name",
    "category",
    "location",
    "projected_return_iso",
  ];
  const STATUSES = [
    { key: "", label: "All", matches: () => true },
    {
      key: "available",
      label: "Available",
      matches: (item) => item.custody === "available",
    },
    {
      key: "checked_out",
      label: "Checked out",
      matches: (item) => item.custody === "checked_out",
    },
    {
      key: "overdue",
      label: "Overdue",
      matches: (item) => item.is_past_due,
      // Longest overdue first.
      sort: "projected_return_iso",
    },
    {
      key: "reserved",
      label: "Reserved",
      matches: (item) => item.has_reservation,
    },
    {
      key: "attention",
      label: "Needs attention",
      matches: (item) => item.condition !== "ok",
    },
    { key: "mine", label: "Mine", matches: isMine },
  ];
  let statusKey = "";
  const RETURN_SEARCH_KEY = "inventoryReturnSearch";
  let sortField = "display_name";
  let sortDesc = false;

  function sameKerberos(value) {
    return (
      Boolean(userKerberos) &&
      (value || "").trim().toLowerCase() === userKerberos
    );
  }

  function isMine(item) {
    return (
      (item.custody === "checked_out" && sameKerberos(item.borrower_kerberos)) ||
      item.reservations.some((reservation) => sameKerberos(reservation.kerberos))
    );
  }

  function findStatus(key) {
    return STATUSES.find((status) => status.key === key) || STATUSES[0];
  }

  function defaultSortField(key) {
    return findStatus(key).sort || "display_name";
  }

  function getViewState() {
    return {
      status: statusKey,
      q: searchEl.value.trim(),
      category: categoryEl.value,
      location: locationEl.value,
      sortField,
      sortDesc,
    };
  }

  function applyViewState(state) {
    statusKey = findStatus(state.status).key;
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
    sortField = SORT_FIELDS.includes(state.sortField)
      ? state.sortField
      : defaultSortField(statusKey);
    sortDesc = Boolean(state.sortDesc);
  }

  function isDefaultViewState(state) {
    return (
      !state.status &&
      !state.q &&
      !state.category &&
      !state.location &&
      state.sortField === "display_name" &&
      !state.sortDesc
    );
  }

  function selectStatus(key) {
    // Switch to the new status's own order unless the user picked a sort.
    if (sortField === defaultSortField(statusKey) && !sortDesc) {
      sortField = defaultSortField(key);
    }
    statusKey = key;
    render();
  }

  function clearFilters() {
    statusKey = "";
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
    if (state.status) {
      params.set("status", state.status);
    }
    if (state.q) {
      params.set("q", state.q);
    }
    if (state.category) {
      params.set("category", state.category);
    }
    if (state.location) {
      params.set("location", state.location);
    }
    if (state.sortField !== defaultSortField(state.status)) {
      params.set("sort", state.sortField);
    }
    if (state.sortDesc) {
      params.set("desc", "1");
    }
    return params;
  }

  function paramsToState(params) {
    return {
      status: params.get("status") || "",
      q: params.get("q") || "",
      category: params.get("category") || "",
      location: params.get("location") || "",
      sortField: params.get("sort") || "",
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

  // Everything except the status, which the menu counts are based on.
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
      // Items without a value (not checked out) go last.
      if (!a[field] !== !b[field]) {
        return a[field] ? -1 : 1;
      }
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

  function fillStatusSelect() {
    for (const { key, label } of STATUSES) {
      statusFilterEl.appendChild(new Option(label, key));
    }
  }

  function updateStatusSelect(items) {
    STATUSES.forEach(({ key, label, matches }, index) => {
      if (key) {
        const count = items.filter(matches).length;
        statusFilterEl.options[index].text = `${label} (${count})`;
      }
    });
    statusFilterEl.value = statusKey;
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

    textCol.append(name, createBadges(item));
    if (item.custody === "checked_out" && item.projected_return_date) {
      const returnBy = document.createElement("span");
      returnBy.className = "inventory-return";
      returnBy.classList.toggle("inventory-return--past-due", item.is_past_due);
      returnBy.textContent = `Return by ${item.projected_return_date}`;
      textCol.appendChild(returnBy);
    }
    textCol.appendChild(meta);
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
    const candidates = filterItems();
    const filtered = sortItems(candidates.filter(findStatus(statusKey).matches));
    if (filtered.length === 0) {
      listEl.replaceChildren(createEmptyRow());
    } else {
      listEl.replaceChildren(...filtered.map(createItemRow));
    }
    updateStatus(filtered.length, allItems.length);
    updateStatusSelect(candidates);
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

    fillStatusSelect();

    const initialState = readInitialState();
    if (initialState) {
      applyViewState(initialState);
      sessionStorage.removeItem(RETURN_SEARCH_KEY);
    }

    searchEl.addEventListener("input", render);
    statusFilterEl.addEventListener("change", () => {
      selectStatus(statusFilterEl.value);
    });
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
    userKerberos = (payload.kerberos || "").trim().toLowerCase();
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
