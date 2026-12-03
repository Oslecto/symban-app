// The board's one Filter menu: Hide subtasks and labels (K158.3, K160). The server renders the list and the URLs;
// this keeps the menu open across the htmx swap, closes the bottom-sheet
// scrim, and traps Tab while the menu is open. Esc is menu.js (data-menu).
(function () {
  "use strict";
  let restore = null;

  function menu() {
    return document.getElementById("board-filter");
  }

  function closeMenu() {
    const root = menu();
    if (!root) return;
    root.open = false;
    root.querySelector("summary")?.focus();
  }

  function shown(element) {
    if (element.checkVisibility) return element.checkVisibility();
    return !element.closest("[hidden]") && element.getClientRects().length > 0;
  }

  function focusables(root) {
    const selector =
      'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), [tabindex]:not([tabindex="-1"])';
    return [...root.querySelectorAll(selector)].filter(shown);
  }

  document.addEventListener("click", (event) => {
    if (event.target.closest?.("[data-filter-close]")) {
      event.preventDefault();
      closeMenu();
    }
  });

  document.body.addEventListener("htmx:beforeRequest", (event) => {
    const elt = event.detail.elt;
    if (!elt?.closest?.("#board-filter, #label-filter-bar")) return;
    document.dispatchEvent(new Event("board:change-started"));
    restore = { id: elt.id || "", inMenu: Boolean(elt.closest("#board-filter")) };
  });

  document.body.addEventListener("htmx:afterRequest", (event) => {
    if (!restore) return;
    document.dispatchEvent(new Event("board:change-ended"));
    if (!event.detail.successful) restore = null;
  });

  document.body.addEventListener("htmx:afterSettle", () => {
    if (!restore) return;
    const root = menu();
    const saved = restore;
    restore = null;
    if (saved.inMenu && root) root.open = true;
    const focus =
      (saved.id && document.getElementById(saved.id)) ||
      (saved.inMenu ? root?.querySelector("summary") : document.getElementById("board-filter-button"));
    focus?.focus();
  });

  document.addEventListener("keydown", (event) => {
    const root = menu();
    if (!root?.open || event.key !== "Tab") return;
    const labels = document.getElementById("labels-popover");
    if (labels && !labels.hidden) return;
    const items = focusables(root);
    if (items.length === 0) return;
    const first = items[0];
    const last = items[items.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  });
})();
