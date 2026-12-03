// One sending state for the forms that post and wait (K164, approved option A):
// '+ Add task', a card's Approve and the modal's comment box. A form opts in
// with data-send="<verb>…" ("Adding…").
//
// 0 ms: the form is aria-busy, its fields read-only, its buttons
// aria-disabled (focus stays where it is) and a second submit is dropped.
// 150 ms without an answer: a 12 px spinner and the verb on the button,
// announced once; once shown it stays at least 300 ms. 4 s: a quiet "Still
// sending…". 10 s: the request times out (hx-request timeout). A failure on
// our side (5xx, offline, timeout) leaves the text in place with an inline
// error and Retry; a 422 still swaps in the form with its own error.
// Reduced motion keeps every state, with a still spinner and no fades.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.Sending = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const DUR = {
    delay: 150,
    minVisible: 300,
    slow: 4000,
    timeout: 10000,
    label: 120,
    grow: 260,
    count: 220,
    exit: 300,
    bubble: 220,
  };
  const EASE = { enter: "cubic-bezier(.2,.8,.2,1)", exit: "cubic-bezier(.4,0,1,1)" };
  const SLOW = "Still sending…";

  // What a failure says, by form: the text is kept and Retry sends it again.
  const FAILED = {
    "Adding…": "Couldn't add the task.",
    "Approving…": "Couldn't approve.",
    "Posting…": "Couldn't post the comment.",
    "Sending…": "Couldn't send your answer.",
  };

  // `hasText`: the form has a field whose text stays; a card's Approve has none.
  function failureText(verb, reason, hasText = true) {
    const what = FAILED[verb] || "Couldn't send.";
    const why = {
      timeout: "The server took too long.",
      offline: "You seem to be offline.",
    }[reason] || "Something went wrong on our side.";
    return `${what} ${why}` + (hasText ? " Your text is kept." : "");
  }

  // How much longer a swap waits so the spinner, once shown, stays 300 ms.
  function swapDelay(shownAt, now) {
    if (shownAt == null) return 0;
    return Math.max(0, DUR.minVisible - (now - shownAt));
  }

  // The swap the element asks for, held back by `delay` ms.
  function delayedSwap(spec, delay) {
    const base = (spec || "innerHTML").replace(/\s*swap:\S+/, "").trim();
    return delay ? `${base} swap:${delay}ms` : base;
  }

  function reasonOf(eventName, detail) {
    if (eventName === "htmx:timeout") return "timeout";
    if (eventName === "htmx:sendError") return "offline";
    return detail?.xhr?.status === 0 ? "offline" : "server";
  }

  // Retry sends the form again as it was sent: with the button that sent it,
  // whose name="action" a two-button form needs (Approve / Reply). A click,
  // not requestSubmit(submitter): htmx 2.0 takes the button's value from the
  // last button clicked in the form and ignores the submit event's submitter.
  function resubmit(form, submitter) {
    if (submitter && submitter.isConnected && form.contains(submitter)) submitter.click();
    else form.requestSubmit();
  }

  if (typeof document === "undefined") {
    return { DUR, EASE, failureText, swapDelay, delayedSwap, reasonOf, resubmit };
  }

  const state = new WeakMap();
  // The button that sent a form last: kept past the failure, for Retry.
  const sentWith = new WeakMap();

  function reduced() {
    return typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  function sendingForm(el) {
    return el?.closest?.("form[data-send]") ?? null;
  }

  // The form that sent the request: once the answer targets another element
  // (a card's Approve swaps the card), detail.elt is that element.
  function requester(detail) {
    return sendingForm(detail?.requestConfig?.elt) || sendingForm(detail?.elt);
  }

  function liveRegion(form) {
    return form.closest("#task-modal")
      ? document.getElementById("task-modal-status")
      : document.getElementById("board-status");
  }

  function announce(form, text) {
    const region = liveRegion(form);
    if (region) region.textContent = text;
  }

  function submitButton(form) {
    return (
      state.get(form)?.submitter ||
      form.querySelector("[data-send-button]") ||
      form.querySelector("button[type=submit]")
    );
  }

  // The button's own verb when a form has two (the modal's Approve / Reply).
  function verbOf(form) {
    return state.get(form)?.submitter?.dataset.sendVerb || form.dataset.send;
  }

  function setBusy(form, on) {
    if (on) form.setAttribute("aria-busy", "true");
    else form.removeAttribute("aria-busy");
    for (const field of form.querySelectorAll("input:not([type=hidden]), textarea")) field.readOnly = on;
    for (const control of form.querySelectorAll("button, select")) {
      if (on) control.setAttribute("aria-disabled", "true");
      else control.removeAttribute("aria-disabled");
    }
  }

  function showSending(form) {
    const entry = state.get(form);
    if (!entry) return;
    const button = submitButton(form);
    if (button) {
      entry.label = button.innerHTML;
      button.innerHTML =
        '<span class="send-spinner" aria-hidden="true"></span><span class="send-verb"></span>';
      button.querySelector(".send-verb").textContent = verbOf(form);
      if (!reduced()) {
        button.querySelector(".send-verb").animate([{ opacity: 0 }, { opacity: 1 }], {
          duration: DUR.label,
          easing: EASE.enter,
        });
      }
    }
    entry.shownAt = performance.now();
    announce(form, verbOf(form));
  }

  function showSlow(form) {
    const hint = document.createElement("p");
    hint.className = "send-hint";
    hint.setAttribute("data-send-hint", "");
    hint.textContent = SLOW;
    submitButton(form)?.parentElement?.append(hint);
  }

  function start(form, submitter) {
    if (submitter && form.contains(submitter)) sentWith.set(form, submitter);
    else sentWith.delete(form);
    clearError(form);
    setBusy(form, true);
    state.set(form, {
      submitter: submitter && form.contains(submitter) ? submitter : null,
      timers: [
        setTimeout(() => showSending(form), DUR.delay),
        setTimeout(() => showSlow(form), DUR.slow),
      ],
      shownAt: null,
      label: null,
    });
  }

  function stop(form) {
    const entry = state.get(form);
    if (!entry) return;
    state.delete(form);
    for (const timer of entry.timers) clearTimeout(timer);
    const button = submitButton(form);
    if (button && entry.label !== null) button.innerHTML = entry.label;
    form.querySelector("[data-send-hint]")?.remove();
    setBusy(form, false);
  }

  function clearError(form) {
    form.querySelector("[data-send-error]")?.remove();
  }

  function fail(form, reason) {
    const verb = verbOf(form);
    stop(form);
    const alert = document.createElement("p");
    alert.className = "send-error";
    alert.setAttribute("role", "alert");
    alert.setAttribute("data-send-error", "");
    const field = form.querySelector("input:not([type=hidden]), textarea");
    alert.append(failureText(verb, reason, Boolean(field)) + " ");
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "send-retry";
    retry.setAttribute("data-send-retry", "");
    retry.textContent = "Retry";
    alert.append(retry);
    form.append(alert);
    (field || retry).focus({ preventScroll: true });
  }

  document.body.addEventListener("htmx:beforeRequest", (event) => {
    const form = sendingForm(event.detail.elt);
    if (!form) return;
    if (state.has(form)) {
      event.preventDefault();
      return;
    }
    start(form, event.detail.requestConfig?.triggeringEvent?.submitter);
  });

  document.body.addEventListener("htmx:beforeSwap", (event) => {
    const form = requester(event.detail);
    const entry = form && state.get(form);
    if (!entry || !event.detail.shouldSwap) return;
    const delay = swapDelay(entry.shownAt, performance.now());
    if (delay) event.detail.swapOverride = delayedSwap(form.getAttribute("hx-swap"), delay);
    beforeSuccess(form);
  });

  for (const name of ["htmx:timeout", "htmx:sendError", "htmx:responseError"]) {
    document.body.addEventListener(name, (event) => {
      const form = requester(event.detail);
      if (form && state.has(form)) fail(form, reasonOf(name, event.detail));
    });
  }

  document.body.addEventListener("htmx:afterRequest", (event) => {
    const form = requester(event.detail);
    if (form && state.has(form) && event.detail.successful) stop(form);
  });

  document.addEventListener("click", (event) => {
    const retry = event.target.closest?.("[data-send-retry]");
    if (!retry) return;
    const form = retry.closest("form[data-send]");
    clearError(form);
    resubmit(form, sentWith.get(form));
  });

  // Esc while sending neither cancels the form nor closes what holds it.
  document.addEventListener(
    "keydown",
    (event) => {
      if (event.key !== "Escape") return;
      const form = sendingForm(event.target);
      if (!form || !state.has(form)) return;
      event.preventDefault();
      event.stopImmediatePropagation();
    },
    true,
  );

  // --- Success motion ----------------------------------------------------

  function beforeSuccess(form) {
    if (form.matches("[data-send-approve]")) holdWaitBox(form);
    if (form.matches("[data-send-modal-answer]")) holdModalBox(form);
  }

  // The modal's answer (K164): the slot comes back empty and the answer
  // lands in the timeline; the old box collapses in the slot meanwhile.
  let modalPending = null;

  function holdModalBox(form) {
    const box = form.closest("[data-waitbox]");
    if (box) modalPending = { ghost: box.cloneNode(true), height: box.offsetHeight };
  }

  function inert(ghost) {
    ghost.setAttribute("aria-hidden", "true");
    ghost.setAttribute("inert", "");
    ghost.removeAttribute("data-waitbox");
    ghost.removeAttribute("id");
    for (const el of ghost.querySelectorAll("[id], [data-live-key]")) {
      el.removeAttribute("id");
      el.removeAttribute("data-live-key");
    }
    ghost.style.overflow = "hidden";
  }

  function collapse(ghost, height) {
    ghost.animate(
      [
        { height: height + "px", opacity: 1 },
        { height: "0px", paddingTop: "0px", paddingBottom: "0px", marginTop: "0px", opacity: 0 },
      ],
      { duration: DUR.exit, easing: EASE.exit },
    ).finished.then(
      () => ghost.remove(),
      () => ghost.remove(),
    );
  }

  function playModalAnswer(slot) {
    const held = modalPending;
    modalPending = null;
    // Only the oob parts had markup: drop the whitespace left between them,
    // so the slot is :empty (hidden) again.
    if (!slot.children.length) slot.textContent = "";
    document.getElementById("comment-text")?.focus({ preventScroll: true });
    if (slot.children.length || !held || reduced()) return;
    inert(held.ghost);
    slot.append(held.ghost);
    collapse(held.ghost, held.height);
    fadeIn(document.querySelector("#task-timeline > li:last-child"));
  }

  document.body.addEventListener("htmx:afterSwap", (event) => {
    const slot = event.detail.elt;
    if (slot?.id !== "task-wait-slot" || !modalPending) return;
    if (event.detail.xhr?.status === 200) playModalAnswer(slot);
    else modalPending = null;
  });

  let pending = null;

  // Card Approve: the answer replaces the card without its box. The old box
  // stays a moment as an inert ghost that fades and collapses (300 ms), then
  // focus goes to the card's title.
  function holdWaitBox(form) {
    const article = form.closest("article[data-task]");
    const box = form.closest("[data-waitbox]");
    if (!article || !box) return;
    pending = {
      taskId: article.dataset.task,
      ghost: box.cloneNode(true),
      index: [...article.children].indexOf(box),
      height: box.offsetHeight,
    };
  }

  function playWaitExit(article) {
    const held = pending;
    pending = null;
    article.querySelector("[data-task-link]")?.focus({ preventScroll: true });
    if (!held || reduced() || article.querySelector("[data-waitbox]")) return;
    inert(held.ghost);
    article.insertBefore(held.ghost, article.children[held.index] || null);
    collapse(held.ghost, held.height);
  }

  function growCard(li) {
    if (!li || reduced()) return;
    const height = li.offsetHeight;
    li.style.overflow = "hidden";
    li.animate(
      [
        { height: "0px", opacity: 0 },
        { height: height + "px", opacity: 1 },
      ],
      { duration: DUR.grow, easing: EASE.enter },
    ).finished.then(
      () => li.style.removeProperty("overflow"),
      () => li.style.removeProperty("overflow"),
    );
  }

  function popCount(el) {
    if (!el || reduced()) return;
    el.animate([{ transform: "scale(1)" }, { transform: "scale(1.35)", offset: 0.4 }, { transform: "scale(1)" }], {
      duration: DUR.count,
      easing: EASE.enter,
    });
  }

  function fadeIn(el) {
    if (!el || reduced()) return;
    el.animate([{ opacity: 0 }, { opacity: 1 }], { duration: DUR.bubble, easing: EASE.enter });
  }

  document.body.addEventListener("htmx:load", (event) => {
    const el = event.detail?.elt || event.target;
    if (!el?.matches) return;
    if (el.matches("form[data-task-created]")) {
      const column = el.dataset.column;
      growCard(document.getElementById("cards-" + column)?.lastElementChild);
      popCount(document.getElementById("count-" + column));
      if (el.dataset.taskCreated) announce(el, `Task ${el.dataset.taskCreated} added.`);
    } else if (el.matches("article[data-task]") && pending && pending.taskId === el.dataset.task) {
      playWaitExit(el);
    } else if (el.matches("form[data-comment-form][data-posted]")) {
      el.querySelector("textarea")?.focus({ preventScroll: true });
      fadeIn(document.querySelector("#task-timeline > li:last-child"));
    }
  });

  return { DUR, EASE, failureText, swapDelay, delayedSwap, reasonOf, resubmit };
});
