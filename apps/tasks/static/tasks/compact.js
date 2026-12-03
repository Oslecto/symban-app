// The compact open card (K163, approved A rev 2). Front only: the modal still
// renders the whole description and the whole timeline (up to 200 entries);
// this hides part of them and gives a quiet button to see the rest.
//
// - Description: clamped to 5 lines with a fade when it is longer; "Show
//   more" opens it whole, then "Show less". Closed, the whole fade band is
//   the button (K368).
// - Timeline: the latest 5 entries; "Show 5 earlier · N hidden" above them
//   reveals 5 more per click. No "show less": reopening the card resets it.
//
// The state lives on the <dialog>, which a new card open replaces, so the
// card always opens compact; a live swap or an edit inside the same modal
// keeps what was revealed, and new entries arrive below it. Motion only on a
// click, never on open or on a live swap; none under reduced motion.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.CompactCard = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const STEP = 5;
  const LINES = 5;
  const EASE = { enter: "cubic-bezier(.2,.8,.2,1)", exit: "cubic-bezier(.4,0,1,1)" };
  const DUR = { open: 220, close: 180, grow: 220, fade: 180, stagger: 30 };

  // How many of `total` entries to show after a swap: the ones shown before
  // plus every entry added since, never fewer than a first page.
  function keepShown(shown, before, total) {
    if (!shown) return Math.min(STEP, total);
    return Math.min(total, Math.max(STEP, shown + Math.max(0, total - before)));
  }

  // A link to one entry (#entry-N, from the top bar's Mentions panel,
  // K115.5) shows at least down to it: index `target` of `total`, -1 for none.
  function withTarget(shown, total, target) {
    return target < 0 ? shown : Math.max(shown, total - target);
  }

  // The button's words for `hidden` entries still hidden.
  function earlierLabel(hidden) {
    const batch = Math.min(STEP, hidden);
    return {
      text: `Show ${batch} earlier`,
      count: hidden > batch ? ` · ${hidden} hidden` : "",
      spoken: hidden > batch ? `, ${hidden} hidden` : "",
    };
  }

  // What the live region says after a reveal of `batch`, `left` still hidden.
  function revealAnnouncement(batch, left) {
    const what = batch === 1 ? "1 earlier update" : `${batch} earlier updates`;
    return `Showing ${what}. ` + (left ? `${left} still hidden.` : "All updates shown.");
  }

  // Delay of each revealed entry, oldest first in the list: the oldest lands last.
  function staggerDelays(batch) {
    return Array.from({ length: batch }, (_, index) => (batch - 1 - index) * DUR.stagger);
  }

  // Clamp only text longer than 5 lines: a 6th line is worth a control.
  function needsClamp(contentHeight, lineHeight) {
    return contentHeight > (LINES + 0.5) * lineHeight;
  }

  // The description's control (K368): closed, the button is the fade band
  // itself, so the whole band opens it; open, "Show less" sits below the text.
  function descControl(open) {
    return { label: open ? "Show less" : "Show more", expanded: String(open), band: !open };
  }

  function reduced() {
    return typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  function dialogOf(el) {
    return el.closest("#task-modal");
  }

  function announce(text) {
    const status = document.getElementById("task-modal-status");
    if (status) status.textContent = text;
  }

  // --- Timeline ----------------------------------------------------------

  const running = [];

  function finishRunning() {
    for (const anim of running.splice(0)) anim.finish();
  }

  function entriesOf(list) {
    return [...list.children].filter((li) => li.classList.contains("tl-item") && !li.hasAttribute("data-earlier"));
  }

  function earlierRow(list) {
    let row = list.querySelector(":scope > [data-earlier]");
    if (row) return row;
    row = list.ownerDocument.createElement("li");
    row.className = "tl-item tl-earlier";
    row.setAttribute("data-earlier", "");
    row.innerHTML =
      '<span class="tl-pin" aria-hidden="true"><i></i></span>' +
      '<button type="button" id="task-timeline-earlier" class="tl-more" data-show-earlier>' +
      '<span data-label></span><span class="tl-more-n" aria-hidden="true" data-count></span>' +
      '<span class="sr-only" data-spoken></span></button>';
    list.prepend(row);
    return row;
  }

  function layoutTimeline(list, shown) {
    const entries = entriesOf(list);
    const hidden = Math.max(0, entries.length - shown);
    entries.forEach((li, index) => {
      li.hidden = index < hidden;
    });
    if (!hidden) {
      list.querySelector(":scope > [data-earlier]")?.remove();
      return;
    }
    const label = earlierLabel(hidden);
    const row = earlierRow(list);
    row.querySelector("[data-label]").textContent = label.text;
    row.querySelector("[data-count]").textContent = label.count;
    row.querySelector("[data-spoken]").textContent = label.spoken;
  }

  function targetIndex(list) {
    const id = typeof location === "undefined" ? "" : location.hash.slice(1);
    return id.startsWith("entry-") ? entriesOf(list).findIndex((li) => li.id === id) : -1;
  }

  function compactTimeline(list, dialog = dialogOf(list)) {
    if (!dialog) return;
    const total = entriesOf(list).length;
    const kept = keepShown(Number(dialog.dataset.tlShown) || 0, Number(dialog.dataset.tlTotal) || 0, total);
    const shown = withTarget(kept, total, targetIndex(list));
    dialog.dataset.tlShown = String(shown);
    dialog.dataset.tlTotal = String(total);
    layoutTimeline(list, shown);
  }

  function grow(items) {
    if (reduced()) return;
    const delays = staggerDelays(items.length);
    items.forEach((li, index) => {
      const height = li.offsetHeight;
      const timing = { delay: delays[index], easing: EASE.enter, fill: "backwards" };
      li.style.overflow = "hidden";
      const heightAnim = li.animate([{ height: "0px", paddingBottom: "0px" }, { height: height + "px" }], {
        ...timing,
        duration: DUR.grow,
      });
      const settle = li.animate(
        [
          { opacity: 0, transform: "translateY(-4px)" },
          { opacity: 1, transform: "none" },
        ],
        { ...timing, duration: DUR.fade },
      );
      running.push(heightAnim, settle);
      heightAnim.finished.then(
        () => li.style.removeProperty("overflow"),
        () => li.style.removeProperty("overflow"),
      );
    });
  }

  function showEarlier(button) {
    const list = button.closest("#task-timeline");
    const dialog = list && dialogOf(list);
    if (!dialog) return;
    finishRunning();
    const entries = entriesOf(list);
    const hiddenBefore = entries.filter((li) => li.hidden).length;
    const batch = Math.min(STEP, hiddenBefore);
    const revealed = entries.slice(hiddenBefore - batch, hiddenBefore);
    const shown = Number(dialog.dataset.tlShown) + batch;
    dialog.dataset.tlShown = String(shown);
    dialog.dataset.tlTotal = String(entries.length);
    layoutTimeline(list, shown);
    const left = hiddenBefore - batch;
    announce(revealAnnouncement(batch, left));
    if (!left && revealed[0]) {
      revealed[0].tabIndex = -1;
      revealed[0].focus({ preventScroll: true });
    }
    grow(revealed);
  }

  // --- Description -------------------------------------------------------

  function clampHeight(body) {
    const style = getComputedStyle(body);
    return LINES * parseFloat(style.lineHeight) + parseFloat(style.paddingTop);
  }

  function descButton(body) {
    let button = body.parentElement.querySelector(":scope > [data-description-more]");
    if (button) return button;
    button = document.createElement("button");
    button.type = "button";
    button.id = "task-description-more";
    button.className = "desc-more";
    button.setAttribute("data-description-more", "");
    button.setAttribute("aria-controls", body.id);
    button.innerHTML = '<span data-label></span><span class="tl-more-chev" aria-hidden="true">▾</span>';
    body.after(button);
    return button;
  }

  function setDescription(body, open) {
    const button = descButton(body);
    const control = descControl(open);
    button.setAttribute("aria-expanded", control.expanded);
    button.querySelector("[data-label]").textContent = control.label;
    button.classList.toggle("desc-band", control.band);
    body.classList.toggle("desc-open", open);
    body.style.maxHeight = open ? "" : clampHeight(body) + "px";
  }

  function compactDescription(body) {
    const dialog = dialogOf(body);
    if (!dialog) return;
    const style = getComputedStyle(body);
    const content = body.scrollHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
    if (!needsClamp(content, parseFloat(style.lineHeight))) {
      body.classList.remove("desc-clamp", "desc-open");
      body.style.maxHeight = "";
      body.parentElement.querySelector(":scope > [data-description-more]")?.remove();
      return;
    }
    body.classList.add("desc-clamp");
    setDescription(body, dialog.dataset.descOpen === "1");
  }

  function toggleDescription(button) {
    const body = document.getElementById(button.getAttribute("aria-controls"));
    const dialog = body && dialogOf(body);
    if (!dialog) return;
    const open = button.getAttribute("aria-expanded") !== "true";
    const from = body.getBoundingClientRect().height;
    dialog.dataset.descOpen = open ? "1" : "";
    setDescription(body, open);
    announce(open ? "Description expanded." : "Description collapsed.");
    if (reduced()) return;
    const to = open ? body.scrollHeight : clampHeight(body);
    body.animate([{ maxHeight: from + "px" }, { maxHeight: to + "px" }], {
      duration: open ? DUR.open : DUR.close,
      easing: open ? EASE.enter : EASE.exit,
    });
  }

  // --- Wiring
  //
  // The buttons have ids that the server's parts lack, so tasks/live.js holds
  // a live swap of their part while one has focus instead of dropping it. ------------------------------------------------------------

  function compact(rootEl) {
    if (!rootEl || typeof rootEl.querySelector !== "function") return;
    const list = rootEl.id === "task-timeline" ? rootEl : rootEl.querySelector("#task-timeline");
    if (list) compactTimeline(list);
    const body =
      rootEl.id === "task-description-body" ? rootEl : rootEl.querySelector("#task-description-body");
    if (body) compactDescription(body);
  }

  // tasks/live.js calls this on the fresh modal it is about to swap in, so
  // its timeline already has the reveal state and the button: a focused
  // "Show earlier" then keeps focus instead of holding the live update.
  function prepareFresh(fresh, dialog) {
    const list = fresh.getElementById("task-timeline");
    if (list && dialog) compactTimeline(list, dialog);
  }

  function boot() {
    document.body.addEventListener("htmx:load", (event) => compact(event.detail?.elt || event.target));
    document.addEventListener("click", (event) => {
      const earlier = event.target.closest?.("[data-show-earlier]");
      if (earlier) return showEarlier(earlier);
      const more = event.target.closest?.("[data-description-more]");
      if (more) toggleDescription(more);
    });
    compact(document.body);
    // The deep link opens its modal on load: bring the linked entry into
    // view once the dialog is shown (CSS :target marks it).
    const id = location.hash.slice(1);
    const target = id.startsWith("entry-") && document.getElementById(id);
    if (target) requestAnimationFrame(() => target.scrollIntoView({ block: "center" }));
  }

  if (typeof document !== "undefined" && document.body) boot();

  return { STEP, DUR, EASE, descControl, prepareFresh, keepShown, withTarget, earlierLabel, revealAnnouncement, staggerDelays, needsClamp };
});
