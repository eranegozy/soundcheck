document.addEventListener("click", (event) => {
  const button = event.target.closest(".message-dismiss");
  if (!button) {
    return;
  }
  button.closest(".message")?.remove();
});
