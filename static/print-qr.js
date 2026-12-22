(function () {
  const dataEl = document.getElementById("sticker-data");
  const template = document.getElementById("sticker-template");
  const previewSheet = document.getElementById("sticker-preview");
  const printSheet = document.getElementById("sticker-print-sheet");
  const printArea = document.getElementById("sticker-print-area");
  const previewEmpty = document.getElementById("preview-empty");
  const printButton = document.getElementById("print-stickers");
  const selectAllButton = document.getElementById("select-all-stickers");
  const clearButton = document.getElementById("clear-stickers");
  const checkboxes = document.querySelectorAll(".sticker-select");

  if (!dataEl || !template || !previewSheet || !printSheet) {
    return;
  }

  const stickers = JSON.parse(dataEl.textContent);
  const stickerById = new Map(stickers.map((s) => [s.item_id, s]));

  function createStickerElement(sticker) {
    const node = template.content.firstElementChild.cloneNode(true);
    node.dataset.itemId = sticker.item_id;
    node.querySelector(".sticker-name").textContent = sticker.display_name;
    node.querySelector(".sticker-location").textContent = sticker.location;
    node.querySelector(".sticker-components").textContent = sticker.components_text;
    node.querySelector(".sticker-qr-fit").innerHTML = sticker.qr_svg;
    return node;
  }

  function selectedIds() {
    return [...checkboxes]
      .filter((cb) => cb.checked)
      .map((cb) => cb.dataset.itemId);
  }

  // 5×6 per page — fits letter printable height with @page 0.25in margins.
  const PRINT_COLS = 5;
  const PRINT_ROWS = 6;
  const STICKERS_PER_PAGE = PRINT_COLS * PRINT_ROWS;

  function renderPreviewSheet(ids) {
    previewSheet.replaceChildren();
    for (const itemId of ids) {
      const sticker = stickerById.get(itemId);
      if (sticker) {
        previewSheet.appendChild(createStickerElement(sticker));
      }
    }
  }

  function renderPrintSheet(ids) {
    printSheet.replaceChildren();
    const selected = [];
    for (const itemId of ids) {
      const sticker = stickerById.get(itemId);
      if (sticker) {
        selected.push(sticker);
      }
    }
    for (let i = 0; i < selected.length; i += STICKERS_PER_PAGE) {
      const page = document.createElement("div");
      page.className = "sticker-print-page";
      for (const sticker of selected.slice(i, i + STICKERS_PER_PAGE)) {
        page.appendChild(createStickerElement(sticker));
      }
      printSheet.appendChild(page);
    }
  }

  function syncPreview() {
    const ids = selectedIds();
    const hasSelection = ids.length > 0;

    if (previewEmpty) {
      previewEmpty.hidden = hasSelection;
    }
    if (printButton) {
      printButton.disabled = !hasSelection;
    }

    renderPreviewSheet(ids);
    renderPrintSheet(ids);
  }

  checkboxes.forEach((checkbox) => {
    checkbox.addEventListener("change", syncPreview);
  });

  if (selectAllButton) {
    selectAllButton.addEventListener("click", () => {
      checkboxes.forEach((cb) => {
        cb.checked = true;
      });
      syncPreview();
    });
  }

  if (clearButton) {
    clearButton.addEventListener("click", () => {
      checkboxes.forEach((cb) => {
        cb.checked = false;
      });
      syncPreview();
    });
  }

  if (printButton && printArea) {
    printButton.addEventListener("click", () => {
      if (!selectedIds().length) {
        return;
      }
      printArea.hidden = false;
      window.print();
      printArea.hidden = true;
    });
  }

  window.addEventListener("afterprint", () => {
    if (printArea) {
      printArea.hidden = true;
    }
  });

  syncPreview();
})();
