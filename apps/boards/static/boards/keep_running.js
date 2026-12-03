// "Keep it running" in a modal over the board (K196). The agents chip's link
// (boards/_agents_chip.html; since K336 the only one on the board) loads
// boards/_keep_running_dialog.html into #keep-running-slot with htmx; without
// JS it opens its page. This opens it as the task modal does
// (tasks/modal.js): showModal() makes the board behind inert, Tab and
// Shift+Tab cycle inside it, Esc (the dialog's own `cancel`), × and a click
// on the backdrop close it, and focus goes back to whoever opened it
// (data-return-focus): the chip for its popover. Found again by selector on close, so a live swap of the chip
// while the modal is open (tasks/live.js) does not lose it. No motion of its
// own, so reduced motion has nothing to turn off.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.KeepRunning = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // Where Tab goes from `active` among the dialog's controls, or null to let
  // the browser move it (it stays inside).
  function nextFocus(items, active, shift, dialog) {
    if (items.length === 0) return null;
    const first = items[0];
    const last = items[items.length - 1];
    if (shift && (active === first || active === dialog)) return last;
    if (!shift && active === last) return first;
    return null;
  }

  // A click on the dialog's own padding also targets the dialog, so the
  // backdrop is told apart by position.
  function onBackdrop(box, target, dialog, x, y) {
    const inside = x >= box.left && x <= box.right && y >= box.top && y <= box.bottom;
    return target === dialog && !inside;
  }

  const FOCUSABLE =
    'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])';

  function boot(doc) {
    const slot = doc.getElementById("keep-running-slot");
    if (!slot) return;
    let returnTo = "";

    const dialog = () => doc.getElementById("keep-running-dialog");
    const shown = (el) => (el.checkVisibility ? el.checkVisibility() : el.getClientRects().length > 0);

    function close() {
      slot.replaceChildren();
      const target = returnTo ? doc.querySelector(returnTo) : null;
      if (target && shown(target)) target.focus();
    }

    function open(el) {
      el.addEventListener("click", (click) => {
        const box = el.getBoundingClientRect();
        if (onBackdrop(box, click.target, el, click.clientX, click.clientY) || click.target.closest("[data-close-dialog]")) el.close();
      });
      el.addEventListener("close", close);
      el.showModal();
      el.querySelector("[data-copy]")?.focus();
    }

    // Where focus goes back on close (the chip's popover closes itself,
    // boards/agents_chip.js).
    doc.addEventListener("click", (event) => {
      const link = event.target.closest?.("[data-keep-running]");
      if (link) returnTo = link.dataset.returnFocus || "";
    });

    doc.addEventListener("keydown", (event) => {
      const el = dialog();
      if (event.key !== "Tab" || !el?.open) return;
      const items = [...el.querySelectorAll(FOCUSABLE)].filter(shown);
      const target = nextFocus(items, doc.activeElement, event.shiftKey, el);
      if (!target) return;
      event.preventDefault();
      target.focus();
    });

    // htmx:load fires on content htmx just added.
    doc.body.addEventListener("htmx:load", (event) => {
      if (event.target.id === "keep-running-dialog") open(event.target);
    });
  }

  if (typeof document !== "undefined" && document.getElementById?.("keep-running-slot")) {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => boot(document));
    else boot(document);
  }

  return { nextFocus, onBackdrop };
});
