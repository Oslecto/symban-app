// Task modal (#15). The server renders a native <dialog id="task-modal">
// (tasks/_modal.html): a card click loads it into #task-modal-slot through
// htmx, and the deep link /b/<board>/t/<task>/ renders it already in the
// page. This script makes it a real modal and keeps the URL in step:
// - showModal(): the board behind is inert; focus moves to the dialog.
// - Tab and Shift+Tab cycle inside it (the explicit focus trap).
// - Esc (the dialog's own `cancel`), × and a click on the backdrop close it.
// - The URL becomes the deep link on open and the board's on close; Back and
//   Forward close and reopen it.
// - On close, focus goes back to the card that opened it (found again by
//   task id, so it works after a deep link and after the board refreshes),
//   or to the board's "Archived" link when the task was archived.
// - If something was saved inside it (any successful htmx POST), the open
//   board's live check runs on close (board:refresh, tasks/live.js): 204
//   when the board already shows the change, else only #board-content is
//   swapped. Not the whole board page again (K84.2).
// - Before each request from inside it, the live region (#task-modal-status)
//   is emptied, so the same result ("Title saved.") is read out again.
// - A form[data-saving] (title, description, "Move to") says
//   "Saving…" from the frame it is sent until the answer (K84.2): aria-busy
//   on the form, its [data-saving-label] reads "Saving…", the live region
//   says it, its fields turn read-only and its buttons aria-disabled. Not
//   `disabled`, which would drop focus; a second send is dropped by the
//   form's hx-sync="this:drop". The answer replaces the form (also a 422);
//   when it does not (a 5xx, the network), the form is put back as it was.
//   The comment box, Add task and the wait boxes use tasks/sending.js (K164).
// - When a swap removes the element that had focus (a saved field, the
//   "Move to" form), focus goes to its replacement: the element with the same
//   id if it is visible, else the first control of the swapped part.
// - K89.1: the click that opens a task (any GET into #task-modal-slot:
//   card, parent chip, Details, breadcrumb, Back/Forward) opens a skeleton
//   of the dialog in that same frame (tasks/_modal_skeleton.html), with the
//   card's key and title; the answer replaces it. Each opening has a token:
//   closing the skeleton aborts its GET, and an answer whose opening is no
//   longer the current one is dropped, so a late answer never reopens the
//   modal. A failed GET turns the skeleton into an alert with "Try again"
//   (none for a 404, the task is gone).
// - K296: the sticky close bar shows the short title once the head has
//   scrolled under it (tasks/modal_bar.js, watched while the dialog is up).
// - K89.2: resting on a card for 80 ms reads its task ahead (see "Read
//   ahead on intent" below); the click then opens it without a second GET.
(function () {
  "use strict";
  const slot = document.getElementById("task-modal-slot");
  // K345: /b/<id>-<slug>/t/<id>-<slug>/, the slugs only decoration.
  const DEEP_LINK = /^\/b\/\d+(?:-[^/]*)?\/t\/(\d+)(?:-[^/]*)?\/$/;
  const FOCUSABLE =
    'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])';

  // Set while closing or reopening because of Back/Forward: the URL is
  // already right, so it must not be pushed again.
  let followingHistory = false;
  let changed = false;
  // What had focus when a request from inside the modal started.
  let focusBefore = { id: "", partId: "" };
  // Stops watching the bound dialog's head (K296, tasks/modal_bar.js).
  let stopBar = () => {};

  function currentDialog() {
    return document.getElementById("task-modal");
  }

  // checkVisibility() also rules out the content of a closed <details>,
  // which Chrome hides with content-visibility and still lays out.
  function isShown(element) {
    if (element.checkVisibility) return element.checkVisibility();
    return !element.closest("[hidden]") && element.getClientRects().length > 0;
  }

  // What an open sheet covers is inert (K360.1, tasks/beside.js): not a stop.
  function modalFocusables(dialog) {
    return [...dialog.querySelectorAll(FOCUSABLE)].filter(
      (element) => isShown(element) && !element.closest("[inert]"),
    );
  }

  function openDialog(dialog) {
    changed = false;
    // Rendered with `open` so it shows without JS; showModal() needs it shut.
    dialog.removeAttribute("open");
    dialog.showModal();
    dialog.focus();
    // The query is the board's view (?subtasks=hide, K82): the deep link and
    // the way back keep it, so a reload shows the same board. The skeleton
    // has no URL: only the server builds a card's (K345), and the answer
    // that replaces the skeleton opens again with it.
    const { url } = dialog.dataset;
    if (!followingHistory && url && location.pathname !== url) {
      history.pushState({ taskModal: true }, "", url + location.search);
    }
    followingHistory = false;
  }

  // An archived task (#20) has no card any more: focus goes to the board's
  // "Archived" link, where it now is.
  function focusCard(taskId) {
    const card = document.querySelector(`[data-task-link="${taskId}"]`);
    (card || document.querySelector("[data-archived-link]"))?.focus();
  }

  function onClose(event) {
    const dialog = event.target;
    // The close event comes a task later: Back then Forward at once closes
    // the old dialog after the new one opened. Leave the new one alone.
    if (dialog !== currentDialog()) return;
    dropOpening();
    stopBar();
    const { taskId } = dialog.dataset;
    const boardUrl = dialog.dataset.boardUrl + location.search;
    slot.replaceChildren();
    if (!followingHistory && DEEP_LINK.test(location.pathname)) {
      history.pushState({}, "", boardUrl);
    }
    followingHistory = false;
    focusCard(taskId);
    // After the focus: the live swap puts it back on the same card.
    if (changed) document.dispatchEvent(new Event("board:refresh"));
  }

  function trapTab(event) {
    const dialog = currentDialog();
    if (event.key !== "Tab" || !dialog?.open) return;
    const items = modalFocusables(dialog);
    if (items.length === 0) return;
    const first = items[0];
    const last = items[items.length - 1];
    const active = document.activeElement;
    if (event.shiftKey && (active === first || active === dialog)) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && active === last) {
      event.preventDefault();
      first.focus();
    }
  }

  function bind(dialog) {
    // A skeleton replaced by its answer never closes: stop watching it here.
    stopBar();
    stopBar = window.ModalBar?.watch(dialog) ?? (() => {});
    dialog.addEventListener("close", onClose);
    dialog.addEventListener("click", (event) => {
      // The dialog has no padding of its own: a click on it is the backdrop.
      if (event.target === dialog) dialog.close();
      if (event.target.closest("[data-close]")) {
        event.preventDefault();
        dialog.close();
      }
    });
    openDialog(dialog);
  }

  document.addEventListener("keydown", trapTab);

  document.body.addEventListener("htmx:afterSwap", (event) => {
    if (event.detail.target !== slot) return;
    opening = null;
    if (currentDialog()) bind(currentDialog());
  });

  const SAVING = "Saving…";

  function savingForm(element) {
    return element?.closest?.("form[data-saving]") ?? null;
  }

  function flag(element, name, on) {
    if (on) element.setAttribute(name, "true");
    else element.removeAttribute(name);
  }

  function setSaving(form, on) {
    flag(form, "aria-busy", on);
    const label = form.querySelector("[data-saving-label]");
    if (label && on) {
      label.dataset.idleText = label.textContent;
      label.textContent = SAVING;
    } else if (label?.dataset.idleText !== undefined) {
      label.textContent = label.dataset.idleText;
      delete label.dataset.idleText;
    }
    for (const field of form.querySelectorAll("input:not([type=hidden]), textarea")) field.readOnly = on;
    for (const control of form.querySelectorAll("button, select")) flag(control, "aria-disabled", on);
  }

  document.body.addEventListener("htmx:beforeRequest", (event) => {
    const dialog = currentDialog();
    if (!dialog?.contains(event.detail.elt)) return;
    const status = document.getElementById("task-modal-status");
    status.textContent = "";
    const target = event.detail.target;
    focusBefore = { id: document.activeElement?.id ?? "", partId: target?.id ?? "" };
    const form = savingForm(event.detail.elt);
    if (form) {
      setSaving(form, true);
      status.textContent = SAVING;
    }
  });

  // htmx:load, not afterSettle: an outerHTML swap settles on the detached old
  // element, whose events never reach the body; load fires on the new content.
  document.body.addEventListener("htmx:load", () => {
    const dialog = currentDialog();
    const lost = document.activeElement === document.body || !document.activeElement;
    if (!dialog?.open || !lost || !focusBefore.partId) return;
    const same = document.getElementById(focusBefore.id);
    const part = document.getElementById(focusBefore.partId);
    const fallback = part && modalFocusables(part)[0];
    (same && isShown(same) ? same : fallback)?.focus();
    focusBefore = { id: "", partId: "" };
  });

  // A save from the modal changes the board: closing asks it to refresh.
  // K103: a save that ends after the modal closed asks at once. Its xhr's
  // loadend, since htmx:afterRequest from a closed modal never reaches here.
  document.body.addEventListener("htmx:beforeSend", (event) => {
    const dialog = currentDialog();
    const { xhr } = event.detail;
    if (event.detail.requestConfig?.verb !== "post" || !dialog?.contains(event.detail.elt)) return;
    xhr.addEventListener("loadend", () => {
      if (xhr.status < 200 || xhr.status >= 400) return;
      if (dialog === currentDialog()) changed = true;
      else document.dispatchEvent(new Event("board:refresh"));
    });
  });

  document.body.addEventListener("htmx:afterRequest", (event) => {
    const dialog = currentDialog();
    if (!dialog?.contains(event.detail.elt)) return;
    // No result took its place ("Title saved."): a 422 says it in its alert.
    const status = document.getElementById("task-modal-status");
    if (status.textContent === SAVING) status.textContent = "";
    // When the answer swapped the form out (the usual case, a 422 too), htmx
    // fires this on the closest part still on the page and the new form is
    // not busy; when nothing was swapped (a 5xx, the network), it is the form.
    const form = savingForm(event.detail.elt);
    if (form) setSaving(form, false);
  });

  // --- The skeleton (K89.1) -------------------------------------------------
  const skeleton = document.getElementById("task-modal-skeleton");
  const TASK_PATH = /^\/t\/(\d+)\/(?:\?|$)/;
  const NOT_LOADED = "Couldn't load this task.";
  const GONE = "This task is no longer available.";
  // The opening whose answer may still fill the slot: { token, xhr, path }.
  let opening = null;
  let openings = 0;

  // The answer of an opening that ended must not land: abort it. Its xhr,
  // not an htmx:abort event, which needs the link still on the page (a link
  // inside the modal is gone with the skeleton).
  function dropOpening() {
    const xhr = opening?.xhr;
    opening = null;
    xhr?.abort();
  }

  function fillFromCard(dialog, taskId) {
    const link = document.querySelector(`[data-task-link="${taskId}"]`);
    if (!link) return;
    dialog.querySelector("[data-skeleton-key]").textContent = link.previousElementSibling?.textContent ?? "";
    for (const title of dialog.querySelectorAll("[data-skeleton-title]")) title.textContent = link.textContent;
    // A subtask's chip says "K54 · Subtasks"; the breadcrumb starts the same.
    const chip = link.closest("[data-card]")?.querySelector('[data-live-key^="parent-chip-"]');
    if (!chip) return;
    dialog.querySelector("[data-skeleton-parent]").textContent = `Subtask of ${chip.textContent.trim().split(" · ")[0]}`;
    dialog.querySelector("[data-skeleton-breadcrumb]").hidden = false;
  }

  function failOpening(token, status) {
    const dialog = currentDialog();
    if (opening?.token !== token || !dialog?.hasAttribute("data-skeleton")) return;
    const { path } = opening;
    opening = null;
    dialog.querySelector("[data-skeleton-body]").hidden = true;
    const error = dialog.querySelector("[data-skeleton-error]");
    error.hidden = false;
    // Set after it shows, so the alert is read out.
    error.querySelector("[data-skeleton-message]").textContent = status === 404 ? GONE : NOT_LOADED;
    const retry = error.querySelector("[data-retry]");
    retry.hidden = status === 404;
    // htmx.ajax rejects on a network error, which this skeleton then shows
    // again (loadend above): nothing more to do with the rejection.
    retry.onclick = () => htmx.ajax("GET", path, { target: slot, swap: "innerHTML" }).catch(() => {});
    if (!retry.hidden) retry.focus();
  }

  function showSkeleton(taskId) {
    const dialog = skeleton.content.firstElementChild.cloneNode(true);
    dialog.dataset.taskId = taskId;
    fillFromCard(dialog, taskId);
    slot.replaceChildren(dialog);
    bind(dialog);
  }

  // The answer of a task read ahead (K89.2), put in place as htmx would.
  // The afterSwap above then binds it and ends the opening.
  function showReadAhead(token, html) {
    if (opening?.token !== token) return;
    htmx.swap(slot, html, { swapStyle: "innerHTML" }, { eventInfo: { target: slot } });
  }

  // The read-ahead failed while its skeleton was up: ask the usual way.
  function getInstead(token, path) {
    if (opening?.token !== token) return;
    opening = null;
    htmx.ajax("GET", path, { target: slot, swap: "innerHTML" }).catch(() => {});
  }

  function openSkeleton(event) {
    const { xhr, requestConfig } = event.detail;
    const taskId = requestConfig?.path?.match(TASK_PATH)?.[1];
    if (!taskId || requestConfig.verb !== "get") return;
    dropOpening();
    disarm();
    const token = ++openings;
    const path = requestConfig.path;
    const ahead = readAhead(taskId);
    if (ahead) {
      // No second GET: the read-ahead answers this click.
      event.preventDefault();
      opening = { token, xhr: null, path };
      if (ahead.html !== undefined) return showReadAhead(token, ahead.html);
      showSkeleton(taskId);
      ahead.promise.then(
        (html) => showReadAhead(token, html),
        () => getInstead(token, path),
      );
      return;
    }
    opening = { token, xhr, path };
    xhr.taskModalOpening = token;
    // Status 0 with the opening still current: the network failed (an abort
    // has already dropped the opening).
    xhr.addEventListener("loadend", () => {
      if (xhr.status === 0 || xhr.status >= 400) failOpening(token, xhr.status);
    });
    showSkeleton(taskId);
  }

  if (skeleton) {
    document.body.addEventListener("htmx:beforeRequest", (event) => {
      if (event.detail.target === slot) openSkeleton(event);
    });
    document.body.addEventListener("htmx:beforeSwap", (event) => {
      if (event.detail.target !== slot) return;
      const token = event.detail.xhr?.taskModalOpening;
      if (token !== undefined && token !== opening?.token) event.detail.shouldSwap = false;
    });
  }

  // --- Read ahead on intent (K89.2) -----------------------------------------
  // Moving the pointer onto a card, or focusing it, and staying 80 ms reads
  // its task ahead with `Purpose: prefetch`, so the server keeps the flash
  // messages for the click (fetch() drops a Sec-Purpose header). The click
  // then uses that answer instead of a second GET. A read-ahead only counts
  // while the board is at the version it was read at (tasks/live.js writes the
  // newest into #board[data-live-version]) and for 15 s; any change sent from
  // this page (an htmx request but a GET, a drag) drops them all. One at a
  // time, at most 10 kept, none on touch, with Save-Data, or while the modal
  // is open.
  const INTENT_MS = 80;
  const READ_AHEAD_MS = 15000;
  const READ_AHEAD_MAX = 10;
  // A read-ahead that hangs gives up, so the next one can start and a click
  // waiting on it falls back to the usual GET (with its error and Try again).
  const READ_AHEAD_TIMEOUT_MS = 10000;
  const readAheads = new Map();
  let intentTimer = null;
  let intentId = null;
  let readingAhead = false;

  function boardVersion() {
    return document.getElementById("board")?.dataset.liveVersion ?? "";
  }

  function readAhead(taskId) {
    const entry = readAheads.get(taskId);
    if (!entry) return null;
    if (entry.version === boardVersion() && Date.now() - entry.at < READ_AHEAD_MS) return entry;
    readAheads.delete(taskId);
    return null;
  }

  function readTaskAhead(taskId) {
    if (readingAhead || readAhead(taskId) || currentDialog()?.open) return;
    readingAhead = true;
    const entry = { version: boardVersion(), at: Date.now(), html: undefined };
    // A session that expired answers 401 (core.middleware), not ok; manual:
    // any redirect is never followed.
    entry.promise = fetch(`/t/${taskId}/`, {
      redirect: "manual",
      headers: { "HX-Request": "true", Purpose: "prefetch" },
      signal: AbortSignal.timeout(READ_AHEAD_TIMEOUT_MS),
    })
      .then((response) => {
        if (!response.ok) throw new Error(`Read-ahead of task ${taskId}: ${response.status}`);
        return response.text();
      })
      .then((html) => {
        entry.html = html;
        return html;
      })
      .finally(() => {
        readingAhead = false;
      });
    // A failed read-ahead is forgotten; the click then asks the usual way.
    entry.promise.catch(() => {
      if (readAheads.get(taskId) === entry) readAheads.delete(taskId);
    });
    readAheads.set(taskId, entry);
    if (readAheads.size > READ_AHEAD_MAX) readAheads.delete(readAheads.keys().next().value);
  }

  function disarm() {
    clearTimeout(intentTimer);
    intentTimer = null;
    intentId = null;
  }

  function arm(taskId) {
    if (intentId === taskId || navigator.connection?.saveData || currentDialog()?.open) return;
    disarm();
    intentId = taskId;
    intentTimer = setTimeout(() => {
      intentTimer = null;
      readTaskAhead(taskId);
    }, INTENT_MS);
  }

  function intentLink(event) {
    return event.target.closest?.("[data-task-link]") ?? null;
  }

  if (skeleton) {
    // pointermove, not pointerover: closing the modal puts a card under a
    // pointer that did not move, which is no intent.
    document.addEventListener("pointermove", (event) => {
      const link = intentLink(event);
      if (link && event.pointerType !== "touch") arm(link.dataset.taskLink);
    });
    document.addEventListener("pointerout", (event) => {
      const link = intentLink(event);
      if (link && !link.contains(event.relatedTarget)) disarm();
    });
    // Focus coming back to a card as the modal closes is no intent: the
    // dialog hands it back from inside itself, and onClose gives it after the
    // slot is emptied (nothing left to lose it).
    document.addEventListener("focusin", (event) => {
      const link = intentLink(event);
      const from = event.relatedTarget;
      if (link && from && !from.closest("dialog")) arm(link.dataset.taskLink);
    });
    document.addEventListener("focusout", (event) => {
      if (intentLink(event)) disarm();
    });
    document.body.addEventListener("htmx:beforeRequest", (event) => {
      if (event.detail.requestConfig?.verb !== "get") readAheads.clear();
    });
    document.addEventListener("board:change-started", () => readAheads.clear());
  }

  window.addEventListener("popstate", () => {
    const dialog = currentDialog();
    const match = location.pathname.match(DEEP_LINK);
    if (dialog?.open && !match) {
      followingHistory = true;
      dialog.close();
    } else if (match && !dialog?.open) {
      followingHistory = true;
      // Rejects when the skeleton is closed (its GET aborted) or the network
      // fails, which the skeleton already shows: nothing more to do with it.
      htmx.ajax("GET", `/t/${match[1]}/`, { target: slot, swap: "innerHTML" }).catch(() => {});
    }
  });

  const initial = currentDialog();
  if (initial?.hasAttribute("data-open")) bind(initial);
})();
