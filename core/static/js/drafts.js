// Drafts kept in this browser (K359.1; Design on K359, comment 18420,
// approved by the owner on request 361). What someone types in a field marked
// `data-draft="<field>"` (with `data-draft-task="<task id>"`) and has not sent
// yet is kept in localStorage, so closing the card, reloading or leaving
// the board does not lose it.
//
// - Key: symban:draft:v1:<person>:<task>:<field>, value {text, saved_at}.
//   The person comes from this script's data-person: two people on one
//   browser never see each other's drafts.
// - Saved 400 ms after the last `input`, and at once when the card closes
//   or the page goes away. Anything that inserts text by script (K360's
//   quote) fires `input`, so the draft follows it. Blank text removes it.
// - The field's [data-draft-hint] reads "Draft saved in this browser ·
//   Discard"; on reopening, "Draft restored from <age>, saved only in this
//   browser · Discard". Discard empties the field and the draft and offers
//   Undo for 8 s. The modal's live region says "Draft saved in this
//   browser" once per field, "Draft restored" and "Draft discarded": never
//   on every key.
// - A 2xx answer to the field's form removes the draft (before the swap, so
//   the fresh empty form finds nothing to restore); a failure keeps it.
// - Every page load drops drafts older than 30 days and keeps the newest
//   50. Signing out (a form[data-sign-out]) removes that person's drafts.
// - The reply to an approval request (K359.3) is the field
//   `answer:<request id>`: a reply sent removes it, and a card or task whose
//   open request is another one (asked again) or none (answered elsewhere)
//   drops its answer drafts when it is drawn.
// - A card on the board with any draft of the person shows its
//   [data-draft-chip] "Draft" (neutral: amber is for a human's pending
//   action), redrawn when the card is, when the task modal closes and when
//   another tab writes a draft.
// - The description (K359.2, option B approved by the owner on request 361) is
//   a field with [data-draft-notice] beside it: it saves on leaving, so a
//   draft is never put back in the editor by itself. The card reopens in
//   read mode with "Unsaved draft from <age> · Continue editing · Discard
//   draft". The draft keeps `base`, the saved description when it began
//   (the form's data-original, tasks/inline_edit.js); a different saved
//   description now shows "The description changed since your draft" with
//   Show latest, and stays said while editing. Text equal to the saved
//   description removes the draft. Esc and Cancel discard it, with Undo
//   for 8 s in the notice.
// - Two tabs: the last write wins; another tab's write never changes the
//   text on screen, only the cards' Draft chips (the `storage` event).
// - Without storage (private window, blocked, full) every call is a no-op:
//   the field works as before, with no hint and no error.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (typeof document !== "undefined") api.start(document);
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const PREFIX = "symban:draft:v1:";
  const MINUTE = 60000;
  const HOUR = 60 * MINUTE;
  const DAY = 24 * HOUR;
  const EXPIRE = 30 * DAY;
  const MAX_DRAFTS = 50;
  const SAVE_DELAY = 400;
  const UNDO_FOR = 8000;

  function key(person, task, field) {
    return `${PREFIX}${person}:${task}:${field}`;
  }

  function read(storage, k) {
    try {
      const value = JSON.parse(storage.getItem(k));
      return value && typeof value.text === "string" && value.text ? value : null;
    } catch {
      // No storage, or a value this version cannot read: no draft.
      return null;
    }
  }

  // Whether a draft is now kept: blank text removes it instead. `extra`
  // holds what the field needs beside the text (the description's base).
  function save(storage, k, text, now, extra) {
    try {
      if (!text.trim()) {
        storage.removeItem(k);
        return false;
      }
      storage.setItem(k, JSON.stringify({ text, saved_at: now, ...extra }));
      return true;
    } catch {
      // No storage or quota full: the field keeps working without a draft.
      return false;
    }
  }

  function remove(storage, k) {
    try {
      storage.removeItem(k);
    } catch {
      // No storage: there is nothing to remove.
    }
  }

  function keysWith(storage, prefix) {
    const keys = [];
    for (let i = 0; i < storage.length; i++) {
      const k = storage.key(i);
      if (k && k.startsWith(prefix)) keys.push(k);
    }
    return keys;
  }

  function savedAt(storage, k) {
    try {
      return Number(JSON.parse(storage.getItem(k)).saved_at) || 0;
    } catch {
      // Unreadable: oldest of all, so it goes first.
      return 0;
    }
  }

  function sweep(storage, now) {
    try {
      const all = keysWith(storage, PREFIX)
        .map((k) => [k, savedAt(storage, k)])
        .sort((a, b) => b[1] - a[1]);
      all.forEach(([k, at], index) => {
        if (now - at > EXPIRE || index >= MAX_DRAFTS) storage.removeItem(k);
      });
    } catch {
      // No storage: nothing to sweep.
    }
  }

  function clearPerson(storage, person) {
    try {
      for (const k of keysWith(storage, `${PREFIX}${person}:`)) storage.removeItem(k);
    } catch {
      // No storage: nothing kept.
    }
  }

  function keysOfTask(storage, person, task) {
    return keysWith(storage, `${PREFIX}${person}:${task}:`);
  }

  // `current`: the id of the task's open request, or null when it has none.
  function dropStaleAnswers(storage, person, task, current) {
    try {
      const keep = `${PREFIX}${person}:${task}:answer:${current}`;
      for (const k of keysOfTask(storage, person, task)) {
        if (k.includes(":answer:") && k !== keep) storage.removeItem(k);
      }
    } catch {
      // No storage: nothing kept.
    }
  }

  function hasDraft(storage, person, task) {
    try {
      return keysOfTask(storage, person, task).some((k) => read(storage, k) !== null);
    } catch {
      // No storage: no draft.
      return false;
    }
  }

  // The server strips the description (update_task), so text that differs
  // only by its outer whitespace is the saved one: a draft like that is
  // already the description and is dropped when the card opens.
  function isSavedDescription(text, saved) {
    return text.trim() === saved.trim();
  }

  // The description saved now is not the one the draft began from
  // (`base`): someone else changed it since. A draft without a base (a
  // comment, an answer) never conflicts.
  function changedSince(draft, saved) {
    return draft.base !== undefined && draft.base !== saved;
  }

  function ago(at, now) {
    const minutes = Math.floor((now - at) / MINUTE);
    if (minutes < 1) return "just now";
    if (minutes < 60) return `${minutes} min ago`;
    const hours = Math.floor(minutes / 60);
    if (hours < 24) return `${hours} h ago`;
    const days = Math.floor(hours / 24);
    return days === 1 ? "1 day ago" : `${days} days ago`;
  }

  // --- The page ----------------------------------------------------------

  function start(doc) {
    const script = doc.currentScript;
    const person = script?.dataset.person;
    if (!person) return;
    const win = doc.defaultView;
    let storage = null;
    try {
      storage = win.localStorage;
    } catch {
      // Blocked site data throws on access: run without drafts.
    }
    const timers = new Map();
    const announced = new Set();
    const undoTimers = new WeakMap();

    sweep(storage, Date.now());

    function fieldKey(field) {
      return key(person, field.dataset.draftTask, field.dataset.draft);
    }

    function hintOf(field) {
      return field.form?.querySelector("[data-draft-hint]") ?? null;
    }

    function announce(field, text) {
      const region = field.closest("#task-modal") ? doc.getElementById("task-modal-status") : null;
      if (region) region.textContent = text;
    }

    function linkButton(label, action) {
      const button = doc.createElement("button");
      button.type = "button";
      button.dataset.draftAction = action;
      button.className =
        "rounded px-1 py-0.5 -my-0.5 font-medium text-text-2 underline underline-offset-2 hover:text-text";
      button.textContent = label;
      return button;
    }

    function dot(accent) {
      const span = doc.createElement("span");
      span.setAttribute("aria-hidden", "true");
      span.className = `h-1.5 w-1.5 flex-none rounded-full ${accent ? "bg-accent" : "bg-text-3"}`;
      return span;
    }

    function text(value, className) {
      const span = doc.createElement("span");
      span.textContent = value;
      if (className) span.className = className;
      return span;
    }

    function separator() {
      const span = text("·");
      span.setAttribute("aria-hidden", "true");
      return span;
    }

    // mode: "saved", "restored" (with the draft's time), "discarded" or null.
    function showHint(field, mode, at) {
      const hint = hintOf(field);
      if (!hint) return;
      hint.replaceChildren();
      hint.hidden = !mode;
      hint.dataset.mode = mode || "";
      if (mode === "saved") {
        hint.append(dot(false), text("Draft saved in this browser"), separator(), linkButton("Discard", "discard"));
      } else if (mode === "restored") {
        hint.append(
          dot(true),
          text("Draft restored", "font-medium text-text"),
          text(`from ${ago(at, Date.now())}, saved only in this browser`),
          separator(),
          linkButton("Discard", "discard"),
        );
      } else if (mode === "discarded") {
        hint.append(text("Draft discarded"), separator(), linkButton("Undo", "undo"));
      }
    }

    function flush(field) {
      const timer = timers.get(field);
      if (timer === undefined) return;
      clearTimeout(timer);
      timers.delete(field);
      store(field);
    }

    function flushAll() {
      for (const field of [...timers.keys()]) flush(field);
    }

    function store(field) {
      if (!field.isConnected) return;
      const k = fieldKey(field);
      const kept = noticeOf(field) ? storeOverSaved(field, k) : save(storage, k, field.value, Date.now());
      if (!kept) {
        showHint(field, null);
        return;
      }
      if (hintOf(field)?.dataset.mode !== "saved") showHint(field, "saved");
      if (!announced.has(k)) {
        announced.add(k);
        announce(field, "Draft saved in this browser");
      }
    }

    function cancelUndo(field) {
      clearTimeout(undoTimers.get(field));
      undoTimers.delete(field);
    }

    function restore(field) {
      if (field.dataset.draftBound) return;
      field.dataset.draftBound = "";
      const draft = read(storage, fieldKey(field));
      if (noticeOf(field)) {
        // Leaving the page with the editor open saves it (inline_edit.js) and
        // the answer never comes: that draft is already the description.
        if (draft && isSaved(draft.text, field)) remove(storage, fieldKey(field));
        // A 422 comes back with the editor open and what was typed in it.
        else if (draft && field.form?.hidden) showNotice(field, draft, false);
        return;
      }
      if (!draft || field.value.trim()) return;
      field.value = draft.text;
      showHint(field, "restored", draft.saved_at);
      announce(field, "Draft restored");
    }

    function restoreIn(element) {
      if (!element?.querySelectorAll) return;
      if (element.matches?.("[data-draft]")) restore(element);
      for (const field of element.querySelectorAll("[data-draft]")) restore(field);
    }

    // What Undo puts back: {text, base?}, for 8 s.
    const undone = new WeakMap();

    function offerUndo(field, draft, show) {
      undone.set(field, draft);
      show();
      announce(field, "Draft discarded");
      cancelUndo(field);
      undoTimers.set(
        field,
        setTimeout(() => {
          undone.delete(field);
          if (hintOf(field)?.dataset.mode === "discarded") showHint(field, null);
          if (noticeOf(field)?.dataset.mode === "discarded") hideNotice(field);
        }, UNDO_FOR),
      );
    }

    // Discard from the hint, while typing: the field goes back to empty (the
    // comment) or to the saved description, and stays open.
    function discard(field) {
      const typed = field.value;
      dropDraft(field);
      field.value = noticeOf(field) ? savedText(field) : "";
      offerUndo(field, { text: typed, base: baseOf(field) }, () => showHint(field, "discarded"));
      field.focus({ preventScroll: true });
    }

    function undo(field) {
      cancelUndo(field);
      const back = undone.get(field) || { text: "" };
      undone.delete(field);
      const extra = back.base === undefined ? undefined : { base: back.base };
      const kept = save(storage, fieldKey(field), back.text, Date.now(), extra);
      announce(field, kept ? "Draft restored" : "");
      if (noticeOf(field) && field.form?.hidden) {
        if (kept) showNotice(field, read(storage, fieldKey(field)), false);
        else hideNotice(field);
        return;
      }
      field.value = back.text;
      showHint(field, kept ? "restored" : null, Date.now());
      field.focus({ preventScroll: true });
    }

    // Removes the draft and whatever was about to be saved.
    function dropDraft(field) {
      clearTimeout(timers.get(field));
      timers.delete(field);
      const k = fieldKey(field);
      remove(storage, k);
      announced.delete(k);
    }

    // --- The description: a notice, not the editor (K359.2) ----------------

    function noticeOf(field) {
      return field.closest("[data-field]")?.querySelector("[data-draft-notice]") ?? null;
    }

    // The saved description, which Esc and Cancel put back (inline_edit.js).
    function savedText(field) {
      return field.form?.dataset.original ?? "";
    }

    function isSaved(text, field) {
      return isSavedDescription(text, savedText(field));
    }

    // The saved description when the draft began: the draft's own, else now's.
    function baseOf(field) {
      if (!noticeOf(field)) return undefined;
      return read(storage, fieldKey(field))?.base ?? savedText(field);
    }

    function storeOverSaved(field, k) {
      const base = baseOf(field);
      if (isSaved(field.value, field) && base === savedText(field)) {
        remove(storage, k);
        return false;
      }
      return save(storage, k, field.value, Date.now(), { base });
    }

    function noticeButton(label, action) {
      const button = doc.createElement("button");
      button.type = "button";
      button.dataset.draftAction = action;
      button.className =
        "rounded-[var(--radius-sm)] border border-border bg-surface px-2.5 py-1 text-xs font-medium text-text hover:border-border-strong";
      button.textContent = label;
      return button;
    }

    function hideNotice(field) {
      const notice = noticeOf(field);
      notice.replaceChildren();
      notice.hidden = true;
      notice.dataset.mode = "";
    }

    // Read mode (`editing` false) offers to continue; while editing, only a
    // conflict stays said, so Save is a choice made knowing it.
    function showNotice(field, draft, editing) {
      const notice = noticeOf(field);
      const conflict = changedSince(draft, savedText(field));
      if (editing && !conflict) {
        hideNotice(field);
        return;
      }
      const icon = text(conflict ? "!" : "✎", "grid h-[18px] w-[18px] flex-none place-items-center rounded-full bg-accent-soft text-[11px] font-bold text-accent");
      icon.setAttribute("aria-hidden", "true");
      const words = text("", "min-w-[12rem] flex-1");
      const actions = text("", "flex flex-wrap gap-1.5");
      const age = ago(draft.saved_at, Date.now());
      if (conflict) {
        words.append(
          text("The description changed since your draft.", "font-semibold text-text"),
          ` Your draft is from ${age}. Saving it replaces the latest version.`,
        );
        const latest = text(savedText(field), "mt-1.5 block whitespace-pre-wrap rounded-r-[var(--radius-sm)] border-l-[3px] border-border-strong bg-surface-2 px-2.5 py-1.5 [overflow-wrap:anywhere]");
        latest.hidden = true;
        latest.dataset.draftLatest = "";
        words.append(latest);
        const show = noticeButton("Show latest", "latest");
        show.setAttribute("aria-expanded", "false");
        actions.append(show);
        if (!editing) actions.append(noticeButton("Continue my draft", "continue"));
      } else {
        words.append(text("Unsaved draft", "font-semibold text-text"), ` from ${age}, only in this browser.`);
        actions.append(noticeButton("Continue editing", "continue"));
      }
      actions.append(noticeButton("Discard draft", "discard"));
      notice.replaceChildren(icon, words, actions);
      notice.dataset.mode = conflict ? "conflict" : "draft";
      notice.hidden = false;
    }

    function toggleLatest(button) {
      const latest = button.closest("[data-draft-notice]").querySelector("[data-draft-latest]");
      latest.hidden = !latest.hidden;
      button.setAttribute("aria-expanded", String(!latest.hidden));
      button.textContent = latest.hidden ? "Show latest" : "Hide latest";
    }

    function showNoticeDiscarded(field) {
      const notice = noticeOf(field);
      notice.replaceChildren(text("Draft discarded"), separator(), linkButton("Undo", "undo"));
      notice.dataset.mode = "discarded";
      notice.hidden = false;
    }

    // Discard from the notice (read mode), or Esc and Cancel while editing:
    // inline_edit.js then puts the saved text back and closes the editor.
    function discardFromNotice(field) {
      const draft = read(storage, fieldKey(field));
      const typed = field.form?.hidden ? draft?.text : field.value;
      if (typed === undefined || (!draft && isSaved(typed, field))) return;
      const base = baseOf(field);
      dropDraft(field);
      showHint(field, null);
      offerUndo(field, { text: typed, base }, () => showNoticeDiscarded(field));
    }

    // Edit (or Continue) with a draft: the editor opens on the draft.
    function openOnDraft(field) {
      const draft = read(storage, fieldKey(field));
      if (!draft) return;
      cancelUndo(field);
      field.value = draft.text;
      showNotice(field, draft, true);
      showHint(field, "restored", draft.saved_at);
      announce(field, "Draft restored");
    }

    function descriptionOf(element) {
      const field = element.closest("[data-field]")?.querySelector("[data-draft]");
      return field && noticeOf(field) ? field : null;
    }

    // Before tasks/inline_edit.js (this script is loaded first, base.html):
    // Edit opens on the draft, and Esc/Cancel see what was typed.
    doc.addEventListener("click", (event) => {
      const edit = event.target.closest?.("[data-edit]");
      const cancel = event.target.closest?.("form[data-inline-edit] [data-cancel]");
      const field = (edit || cancel) && descriptionOf(edit || cancel);
      if (!field) return;
      if (edit) openOnDraft(field);
      else discardFromNotice(field);
    });

    doc.addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || !event.target.matches?.("[data-draft]")) return;
      if (noticeOf(event.target) && !event.target.form?.hidden) discardFromNotice(event.target);
    });

    doc.addEventListener("input", (event) => {
      const field = event.target;
      if (!field?.matches?.("[data-draft]")) return;
      cancelUndo(field);
      clearTimeout(timers.get(field));
      timers.set(
        field,
        setTimeout(() => {
          timers.delete(field);
          store(field);
        }, SAVE_DELAY),
      );
    });

    doc.addEventListener("click", (event) => {
      const button = event.target.closest?.(
        "[data-draft-hint] [data-draft-action], [data-draft-notice] [data-draft-action]",
      );
      const holder = button?.closest("form") ?? button?.closest("[data-field]");
      const field = holder?.querySelector("[data-draft]");
      if (!field) return;
      const action = button.dataset.draftAction;
      const inNotice = Boolean(button.closest("[data-draft-notice]"));
      if (action === "latest") toggleLatest(button);
      else if (action === "continue") field.closest("[data-field]").querySelector("[data-edit]").click();
      else if (action === "discard" && inNotice) discardFromNotice(field);
      else if (action === "discard") discard(field);
      else undo(field);
    });

    // Sending: keep what is on screen first, so a failure leaves the draft.
    doc.addEventListener("submit", (event) => {
      const form = event.target;
      if (form.matches?.("form[data-sign-out]")) {
        clearPerson(storage, person);
        return;
      }
      for (const field of form.querySelectorAll?.("[data-draft]") ?? []) {
        clearTimeout(timers.get(field));
        timers.delete(field);
        store(field);
      }
    });

    // htmx:beforeSwap comes before the swap, which a sending form may delay
    // (tasks/sending.js); the fresh form must not find the sent text.
    doc.addEventListener("htmx:beforeSwap", (event) => {
      const status = event.detail?.xhr?.status;
      if (!(status >= 200 && status < 300)) return;
      const form = event.detail.requestConfig?.elt?.closest?.("form");
      for (const field of form?.querySelectorAll?.("[data-draft]") ?? []) {
        clearTimeout(timers.get(field));
        timers.delete(field);
        cancelUndo(field);
        const k = fieldKey(field);
        remove(storage, k);
        announced.delete(k);
      }
    });

    // --- Answers and the cards' Draft chip (K359.3) -----------------------

    function openRequest(scope) {
      return scope.querySelector("[data-wait-request]")?.dataset.waitRequest ?? null;
    }

    // A card, or the task modal (its task from its comment box), says which
    // request is open now; the answers to any other one are dropped.
    function dropStaleIn(element) {
      const cards = [...(element.querySelectorAll?.("article[data-task]") ?? [])];
      if (element.matches?.("article[data-task]")) cards.push(element);
      for (const card of cards) dropStaleAnswers(storage, person, card.dataset.task, openRequest(card));
      const modal = element.closest?.("#task-modal") ?? element.querySelector?.("#task-modal");
      const task = modal?.querySelector("[data-draft-task]")?.dataset.draftTask;
      const slot = modal?.querySelector("#task-wait-slot");
      if (task && slot) dropStaleAnswers(storage, person, task, openRequest(slot));
    }

    function drawChips(element) {
      const cards = [...(element.querySelectorAll?.("article[data-task]") ?? [])];
      if (element.matches?.("article[data-task]")) cards.push(element);
      for (const card of cards) {
        const chip = card.querySelector("[data-draft-chip]");
        if (chip) chip.hidden = !hasDraft(storage, person, card.dataset.task);
      }
    }

    function redraw(element) {
      dropStaleIn(element);
      drawChips(element);
    }

    doc.addEventListener("htmx:load", (event) => {
      const element = event.detail?.elt || event.target;
      restoreIn(element);
      redraw(element);
    });
    // The card's dialog closing (close does not bubble) and the page going.
    doc.addEventListener(
      "close",
      () => {
        flushAll();
        drawChips(doc.body);
      },
      true,
    );
    win.addEventListener("pagehide", flushAll);
    win.addEventListener("storage", (event) => {
      if (event.key === null || event.key.startsWith(PREFIX)) drawChips(doc.body);
    });
    restoreIn(doc.body || doc.documentElement);
    redraw(doc.body || doc.documentElement);
  }

  return {
    key,
    read,
    save,
    remove,
    sweep,
    clearPerson,
    dropStaleAnswers,
    hasDraft,
    isSavedDescription,
    changedSince,
    ago,
    start,
  };
});
