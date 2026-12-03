// The task modal's size (K388, option B on request 419): full screen, as
// since K363, or centred. The toggle next to × ([data-size-toggle], in
// tasks/_modal_size_toggle.html) switches it, and the choice is kept in this
// browser for every board and card. Only "centered" is stored under
// "task-modal-size"; nothing, an unknown value or blocked storage means full
// screen.
//
// base.html loads this script in the <head>, without defer and before the
// stylesheets, like the theme (K50): <html data-modal-size="centered"> is set
// before the first paint, so the skeleton (K89.1), the htmx answer and the
// direct link all open at the saved size and never jump. app.css sizes the
// dialog and swaps the toggle's icon and name from that attribute alone, so
// nothing has to repaint the button after a swap. Another tab's choice
// follows live (the `storage` event).
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (typeof document !== "undefined") api.start(document, window);
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const KEY = "task-modal-size";
  const ATTRIBUTE = "data-modal-size";
  // The resize transition in app.css (.task-modal.resizing) lasts 160 ms.
  const RESIZE_MS = 200;

  // Reading window.localStorage itself throws when the browser blocks storage.
  function storageOf(win) {
    try {
      return win.localStorage;
    } catch (blocked) {
      return null;
    }
  }

  function readSize(storage) {
    try {
      return storage && storage.getItem(KEY) === "centered" ? "centered" : "full";
    } catch (blocked) {
      return "full";
    }
  }

  function saveSize(storage, size) {
    if (!storage) return;
    try {
      if (size === "centered") storage.setItem(KEY, "centered");
      else storage.removeItem(KEY);
    } catch (blocked) {
      // Storage turned off: the choice lasts for this page only.
    }
  }

  function show(root, size) {
    if (size === "centered") root.setAttribute(ATTRIBUTE, "centered");
    else root.removeAttribute(ATTRIBUTE);
  }

  function apply(root, storage) {
    show(root, readSize(storage));
  }

  // The next size comes from the page, not the storage: with storage
  // blocked the button still switches this page.
  function toggle(root, storage) {
    const next = root.getAttribute(ATTRIBUTE) === "centered" ? "full" : "centered";
    show(root, next);
    saveSize(storage, next);
    return next;
  }

  function start(doc, win) {
    const root = doc.documentElement;
    apply(root, storageOf(win));
    doc.addEventListener("click", (event) => {
      const button = event.target.closest && event.target.closest("[data-size-toggle]");
      if (!button) return;
      const dialog = button.closest(".task-modal");
      if (dialog) dialog.classList.add("resizing");
      toggle(root, storageOf(win));
      if (dialog) win.setTimeout(() => dialog.classList.remove("resizing"), RESIZE_MS);
    });
    win.addEventListener("storage", (event) => {
      if (event.key === KEY || event.key === null) apply(root, storageOf(win));
    });
  }

  return { KEY, readSize, saveSize, apply, toggle, storageOf, start };
});
