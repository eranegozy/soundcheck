window.initInventoryReturn = function () {
  const link = document.querySelector(".back-to-inventory");
  if (!link) {
    return;
  }

  const saved = sessionStorage.getItem("inventoryReturnSearch");
  if (saved) {
    link.href = `${link.dataset.inventoryIndex || "/"}${saved}`;
  }
};
