// Inline edit in the task modal (#15, v6): the title and the description
// (tasks/_title_field.html, tasks/_description_field.html). Each field is a
// [data-field] with a read view ([data-read]), [data-edit] buttons that
// start editing and a hidden form[data-inline-edit] that htmx posts to
// tasks:edit, the same update_task use case as the MCP tool. The title's
// button is its text; the description's read view is rendered Markdown
// (links must stay clickable), so its first [data-edit] is a separate Edit
// button, hidden while the form is open.
// - Click (or Enter/Space on) a [data-edit]: the form shows, focused.
// - Enter (title), Cmd+Enter on a Mac or Ctrl+Enter elsewhere (both,
//   js/send_keys.js, K362) or Save: save. Leaving the field
//   (focus goes outside the form) saves too.
// - Esc or Cancel: put the saved text back and close the form. Esc does not
//   close the modal: the keydown is cancelled, which stops the dialog's own
//   close request.
// - Nothing changed: no request, the form just closes.
// The server answers with the field in read mode (or in edit mode with the
// error, 422); modal.js puts focus back and the live region says the result.
// "in column X" ([data-focus]) focuses the "Move to" select.
// An aria-disabled [data-edit] (a checklist click in flight) does nothing.
// Optimistic save (K89.3): when the form is sent, the read view shows the
// typed text at once (the title as typed; the description as plain text,
// or its prompt when emptied) and focus goes to the field's Edit trigger,
// unless the save came from leaving the field. While the POST is out the
// field is aria-busy, its [data-edit] controls aria-disabled, and after
// 400 ms a "Saving…" note shows. The answer replaces the whole field: the
// saved text (200) or the form with the error (422). With no answer (the
// network, a 5xx) the read view comes back as it was and the form reopens
// with the typed text and an alert; a save gets 10 s (hx-request timeout)
// before it counts as not answered. If the modal was closed meanwhile, the
// board's live region says the save failed. A save made by pressing
// something outside the field waits for the press to end before showing
// the read view or the answer, so that press still clicks what was under
// it (K104).

(function () {
  "use strict";
  function partsOf(form) {
    const field = form.closest("[data-field]");
    return {
      field,
      read: field.querySelector("[data-read]"),
      trigger: field.querySelector("[data-edit]"),
      input: form.querySelector("input[type=text], textarea"),
    };
  }

  function startEdit(pressed) {
    const form = pressed.closest("[data-field]").querySelector("form[data-inline-edit]");
    const { read, trigger, input } = partsOf(form);
    read.hidden = true;
    trigger.hidden = true;
    form.hidden = false;
    input.focus();
    if (input.tagName === "INPUT") input.select();
    else input.setSelectionRange(input.value.length, input.value.length);
  }

  function stopEdit(form, { focusTrigger }) {
    const { read, trigger, input } = partsOf(form);
    input.value = form.dataset.original;
    input.removeAttribute("aria-invalid");
    form.querySelector("[role=alert]")?.remove();
    // Hidden first: the blur that the focus move causes then finds the form
    // closed and does not save.
    form.hidden = true;
    read.hidden = false;
    trigger.hidden = false;
    if (focusTrigger) trigger.focus();
  }

  function save(form, { focusTrigger }) {
    form.dataset.leaving = focusTrigger ? "" : "true";
    // A form htmx already swapped out (removing the focused input fires a
    // focusout) would submit natively; one with a request in flight would
    // post twice.
    if (!form.isConnected || form.classList.contains("htmx-request")) return;
    const { input } = partsOf(form);
    if (input.value === form.dataset.original) {
      stopEdit(form, { focusTrigger });
      return;
    }
    form.requestSubmit();
  }

  document.addEventListener("click", (event) => {
    const trigger = event.target.closest("[data-edit]");
    if (trigger) {
      // A checklist click in flight (tasks/checklist.js): the editor would open
      // on the text from before it.
      if (trigger.getAttribute("aria-disabled") !== "true") startEdit(trigger);
      return;
    }
    const cancel = event.target.closest("form[data-inline-edit] [data-cancel]");
    if (cancel) stopEdit(cancel.form, { focusTrigger: true });
    const focusTarget = event.target.closest("[data-focus]");
    if (focusTarget) {
      const target = document.getElementById(focusTarget.dataset.focus);
      target?.scrollIntoView({ block: "center", behavior: "smooth" });
      target?.focus({ preventScroll: true });
    }
  });

  document.addEventListener("keydown", (event) => {
    const form = event.target.closest?.("form[data-inline-edit]");
    if (!form || form.hidden) return;
    const isTitle = event.target.tagName === "INPUT";
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      stopEdit(form, { focusTrigger: true });
    } else if ((isTitle && event.key === "Enter") || SendKeys.isSendKey(event)) {
      event.preventDefault();
      save(form, { focusTrigger: true });
    }
  });

  // A press on the form's own buttons (Save, Cancel) is not "leaving": Safari
  // does not focus buttons on click, so the blur's relatedTarget is null there.
  let pressedForm = null;
  // A press in progress (K104): see the optimistic save below.
  let pressing = false;
  document.addEventListener("pointerdown", (event) => {
    pressedForm = event.target.closest?.("form[data-inline-edit]") ?? null;
    pressing = true;
  });
  for (const type of ["pointerup", "pointercancel"]) {
    document.addEventListener(type, () => {
      pressing = false;
    });
  }

  document.addEventListener("focusout", (event) => {
    const form = event.target.closest?.("form[data-inline-edit]");
    if (!form || form.hidden || form.contains(event.relatedTarget) || pressedForm === form) return;
    // Focus left for something else (a click elsewhere, Tab past Cancel): do
    // not pull it back.
    save(form, { focusTrigger: false });
  });

  // --- Optimistic save (K89.3) ---------------------------------------------
  const SAVING_NOTE_AFTER_MS = 400;
  const NOT_SAVED =
    "Not saved: check your connection and try again. Your text is kept.";

  function editControls(field) {
    return field.querySelectorAll("[data-edit]");
  }

  function optimisticTitle(read, typed) {
    read.querySelector("[data-edit]").textContent = typed.trim().replace(/\s+/g, " ");
  }

  function optimisticDescription(field, read, typed) {
    const parts = field.querySelector("template[data-optimistic]").content.cloneNode(true);
    const text = parts.querySelector("[data-optimistic-text]");
    if (typed.trim()) {
      text.textContent = typed;
      read.replaceChildren(text);
    } else {
      read.replaceChildren(parts.querySelector("[data-edit]"));
    }
  }

  // No answer took the field's place: back to editing, as the person left it.
  function notSaved(form, readBefore, key) {
    const { read, trigger, input } = partsOf(form);
    if (!form.isConnected) {
      // The modal was closed meanwhile: say it on the board.
      const status = document.getElementById("board-status");
      if (status) status.textContent = `${key}: ${form.dataset.inlineEdit} not saved.`;
      return;
    }
    read.innerHTML = readBefore;
    read.hidden = true;
    trigger.hidden = true;
    form.hidden = false;
    const alert = document.createElement("p");
    alert.dataset.notSaved = "";
    alert.setAttribute("role", "alert");
    alert.className = "mt-1.5 text-xs font-medium text-err";
    form.append(alert);
    // Set once on the page, so the alert is read out.
    alert.textContent = NOT_SAVED;
    input.focus();
  }

  // K104: a field left by pressing something else must not change height
  // before that press ends (the read view is shorter than the form), or what
  // was pressed moves from under the pointer and its click is lost. Run `change`
  // once the press is over: the click is dispatched with pointerup, before
  // this timeout. With no press going on, run it now.
  function afterPress(change) {
    if (!pressing) {
      change();
      return;
    }
    const ended = () => {
      document.removeEventListener("pointerup", ended);
      document.removeEventListener("pointercancel", ended);
      setTimeout(change);
    };
    document.addEventListener("pointerup", ended);
    document.addEventListener("pointercancel", ended);
  }

  // The answer to a save can come during that press too (a fast server).
  document.body.addEventListener("htmx:beforeSwap", (event) => {
    const { target, serverResponse } = event.detail;
    if (!pressing || !event.detail.shouldSwap || !target.matches?.("[data-field]")) return;
    event.detail.shouldSwap = false;
    afterPress(() => {
      if (target.isConnected) htmx.swap(target, serverResponse, { swapStyle: "outerHTML" });
    });
  });

  // The typed text in read mode, the form hidden.
  function showOptimistic(form, typed) {
    const { field, read, trigger } = partsOf(form);
    if (form.dataset.inlineEdit === "title") optimisticTitle(read, typed);
    else optimisticDescription(field, read, typed);
    form.querySelector("[data-not-saved]")?.remove();
    // Hidden first: the blur of the focused input then finds the form closed.
    form.hidden = true;
    read.hidden = false;
    trigger.hidden = false;
  }

  document.body.addEventListener("htmx:beforeRequest", (event) => {
    const form = event.detail.elt;
    if (!form.matches?.("form[data-inline-edit]") || !form.closest("[data-field]")) return;
    const { field, read, trigger, input } = partsOf(form);
    const key = document.getElementById("task-modal-key")?.textContent ?? "";
    const readBefore = read.innerHTML;
    const typed = input.value;
    const leaving = form.dataset.leaving === "true";
    delete form.dataset.leaving;
    let settled = false;
    if (leaving) {
      afterPress(() => {
        if (!settled && form.isConnected) showOptimistic(form, typed);
      });
    } else {
      showOptimistic(form, typed);
      trigger.focus();
    }
    field.setAttribute("aria-busy", "true");
    for (const control of editControls(field)) control.setAttribute("aria-disabled", "true");
    const note = field.querySelector("[data-saving-note]");
    const timer = setTimeout(() => {
      if (note) note.hidden = false;
    }, SAVING_NOTE_AFTER_MS);
    // On the form itself: once the modal is closed it is detached, and its
    // events no longer reach the body.
    form.addEventListener(
      "htmx:afterRequest",
      (done) => {
        settled = true;
        clearTimeout(timer);
        if (note) note.hidden = true;
        field.removeAttribute("aria-busy");
        for (const control of editControls(field)) control.removeAttribute("aria-disabled");
        // A 200 or a 422 swapped the field out; nothing to put back. A timeout
        // (hx-request, 10 s) lands here as a failure too.
        if (!done.detail.successful) notSaved(form, readBefore, key);
      },
      { once: true },
    );
  });
})();
