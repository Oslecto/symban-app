// An htmx request on the board that fails (4xx/5xx) and has no error
// handling of its own shows a toast (K214.2, D4): it stays until closed, one
// per message, and on 404/403 offers "Refresh board", since the card it
// acted on is gone or out of reach. Before this the failure went unnoticed:
// base.html's htmx-config swaps nothing on [45]...
//
// Requests that already say what failed are left alone: the sending forms
// (tasks/sending.js), the modal's inline edits (tasks/inline_edit.js), its
// card fields (tasks/card_field.js), the description checklist
// (tasks/checklist.js) and opening a card, whose skeleton says it
// (tasks/modal.js). The board's poll uses fetch(), not htmx.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.HtmxErrors = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const GONE = { text: "This card is no longer available.", refresh: true };
  const OURS = { text: "Something went wrong on our side. Try again.", refresh: false };
  const OWN_HANDLING = "form[data-send], form[data-inline-edit], form[data-field-form], #task-description-field";
  const MODAL_SLOT = "task-modal-slot";

  function messageFor(status) {
    if (status === 404 || status === 403) return GONE;
    return status >= 400 ? OURS : null;
  }

  // `requestConfig.elt` too: once the answer targets another element (a
  // card's Approve swaps the card), detail.elt is that element.
  function handledElsewhere(detail) {
    const elements = [detail?.elt, detail?.requestConfig?.elt];
    if (elements.some((el) => el?.closest?.(OWN_HANDLING))) return true;
    return detail?.target?.id === MODAL_SLOT;
  }

  // With a modal dialog open (showModal) the rest of the page is inert: a
  // toast in the page's #toasts would sit dimmed under the backdrop, its
  // buttons dead and its alert never read out. So it goes inside the dialog,
  // and leaves with it: closing the task modal already refreshes the board.
  function toastHost(doc) {
    const modal = doc.querySelector("dialog:modal");
    if (modal) {
      let box = modal.querySelector(":scope > .modal-toasts");
      if (!box) {
        box = doc.createElement("div");
        box.className = "modal-toasts";
        modal.append(box);
      }
      return box;
    }
    let toasts = doc.getElementById("toasts");
    if (!toasts) {
      toasts = doc.createElement("div");
      toasts.id = "toasts";
      doc.body.append(toasts);
    }
    return toasts;
  }

  // Behind an open task modal the address is the card's own link
  // (/b/<board>/t/<task>/), a 404 once the card is gone: refresh to the
  // board, keeping its view (?q=...), as closing the modal does.
  function refreshUrl(doc, here) {
    const boardUrl = doc.querySelector("dialog:modal")?.dataset?.boardUrl;
    return boardUrl ? boardUrl + here.search : here.href;
  }

  if (typeof document === "undefined") return { messageFor, handledElsewhere, toastHost, refreshUrl };

  function button(text, className, onClick) {
    const el = document.createElement("button");
    el.type = "button";
    el.className = className;
    el.textContent = text;
    el.addEventListener("click", onClick);
    return el;
  }

  function show({ text, refresh }) {
    const toasts = toastHost(document);
    const shown = [...toasts.querySelectorAll("[data-error-toast]")];
    if (shown.some((toast) => toast.dataset.errorToast === text)) return;
    // role=alert: inserted whole, so it is read out once.
    const toast = document.createElement("p");
    toast.className = "toast";
    toast.setAttribute("role", "alert");
    toast.dataset.errorToast = text;
    const mark = document.createElement("span");
    mark.className = "toast-mark-error";
    mark.setAttribute("aria-hidden", "true");
    mark.textContent = "!";
    const message = document.createElement("span");
    message.textContent = text;
    toast.append(mark, message);
    if (refresh) toast.append(button("Refresh board", "toast-action", () => location.assign(refreshUrl(document, location))));
    const close = button("×", "toast-close", () => toast.remove());
    close.setAttribute("aria-label", "Dismiss");
    toast.append(close);
    toasts.append(toast);
  }

  document.body.addEventListener("htmx:responseError", (event) => {
    if (handledElsewhere(event.detail)) return;
    const message = messageFor(event.detail.xhr?.status);
    if (message) show(message);
  });

  return { messageFor, handledElsewhere, toastHost, refreshUrl };
});
