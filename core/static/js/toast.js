(function () {
  "use strict";
  const DISMISS_AFTER_MS = 5000;

  function arm(root) {
    if (!root || typeof root.querySelectorAll !== "function") return;
    root.querySelectorAll("[data-toast]").forEach((toast) => {
      if (toast.dataset.armed) return;
      toast.dataset.armed = "1";
      window.setTimeout(() => toast.remove(), DISMISS_AFTER_MS);
    });
  }

  document.addEventListener("DOMContentLoaded", () => arm(document));
  // A toast that waits to be dismissed (K157.5: "Archived <name>. Undo").
  document.addEventListener("click", (event) => {
    event.target.closest?.("[data-toast-close]")?.closest(".toast")?.remove();
  });
  document.addEventListener("htmx:afterSwap", (event) => arm(event.detail.target));
  document.addEventListener("htmx:oobAfterSwap", (event) => arm(event.detail.target));

  // A refusal said in a toast from a script (K212.2: a blocked card dragged
  // right, or its "Move to <last column>"): no check mark, read out at once.
  function showToast(message) {
    const toasts = document.getElementById("toasts");
    if (!toasts) return;
    const toast = document.createElement("p");
    toast.className = "toast";
    toast.setAttribute("role", "alert");
    toast.dataset.toast = "";
    toast.textContent = message;
    toasts.replaceChildren(toast);
    arm(toasts);
  }

  // Called by tasks/drag.js and tasks/subtasks.js.
  window.showToast = showToast;
})();
