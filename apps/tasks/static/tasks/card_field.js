// The open card's fields (K268, the owner's option B; tasks/_card_field.html).
// Each [data-card-field] shows its value ([data-field-read]) and an Edit
// button ([data-field-edit]); the editor is a hidden form[data-field-form]
// that htmx posts to tasks:field (update_task, as the MCP tool).
// - Edit: the form shows, its control focused; the read view and Edit hide.
// - Save, Enter (Cmd/Ctrl+Enter in a long text, where Enter is a new line,
//   js/send_keys.js;
//   a select has no Enter submit of its own): save. tasks/modal.js says
//   "Saving…" while it is out and puts focus on Edit when the answer (the
//   field in read mode) replaces it; a 422 comes back with the form open.
// - Esc or Cancel: put the saved value back and close; focus goes to Edit.
//   Esc does not close the modal: the keydown is cancelled, which stops the
//   dialog's own close request.
// - No answer (the network, a 5xx, the 10 s timeout): the form stays open
//   with what was typed and says so, next to the field.
// - The "Saved"/"Cleared" note of an answer fades out after 2.5 s (at once
//   with reduced motion); the modal's live region already said it.
// Its own scope: classic scripts share one, and inline_edit.js already
// declares NOT_SAVED and partsOf.
(() => {
  "use strict";
  const NOT_SAVED = "Couldn't save. Try again.";
  const SAVED_NOTE_MS = 2500;
  const FADE_MS = 200;

  function partsOf(element) {
    const field = element.closest("[data-card-field]");
    return {
      field,
      read: field.querySelector("[data-field-read]"),
      edit: field.querySelector("[data-field-edit]"),
      form: field.querySelector("form[data-field-form]"),
    };
  }

  function controlOf(form) {
    return form.querySelector("[name=value]");
  }

  function openEditor(button) {
    const { read, edit, form } = partsOf(button);
    read.hidden = true;
    edit.hidden = true;
    form.hidden = false;
    const control = controlOf(form);
    control.focus();
    if (control.tagName === "INPUT" && control.type !== "date") control.select();
  }

  function closeEditor(form) {
    const { read, edit } = partsOf(form);
    const control = controlOf(form);
    control.value = form.dataset.original;
    control.removeAttribute("aria-invalid");
    for (const alert of form.querySelectorAll("[role=alert]")) alert.remove();
    form.hidden = true;
    read.hidden = false;
    edit.hidden = false;
    edit.focus();
  }

  document.addEventListener("click", (event) => {
    const edit = event.target.closest("[data-card-field] [data-field-edit]");
    if (edit) {
      openEditor(edit);
      return;
    }
    const cancel = event.target.closest("form[data-field-form] [data-field-cancel]");
    if (cancel) closeEditor(cancel.form);
  });

  document.addEventListener("keydown", (event) => {
    const form = event.target.closest?.("form[data-field-form]");
    if (!form || form.hidden) return;
    const tag = event.target.tagName;
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      closeEditor(form);
    } else if (event.key === "Enter" && tag === "SELECT" && !SendKeys.isSendKey(event)) {
      // Cmd/Ctrl+Enter in the form is js/send_keys.js's (K362).
      event.preventDefault();
      form.requestSubmit();
    }
  });

  document.body.addEventListener("htmx:beforeRequest", (event) => {
    const form = event.detail.elt;
    if (form.matches?.("form[data-field-form]")) form.querySelector("[data-not-saved]")?.remove();
  });

  document.body.addEventListener("htmx:afterRequest", (event) => {
    const form = event.detail.elt;
    // A 200 or a 422 swapped the field out; the event then fires elsewhere.
    if (!form.matches?.("form[data-field-form]") || !form.isConnected || event.detail.successful) return;
    const alert = document.createElement("p");
    alert.dataset.notSaved = "";
    alert.setAttribute("role", "alert");
    alert.className = "text-xs font-medium text-err";
    form.querySelector("[data-saving-label]").parentElement.before(alert);
    // Set once on the page, so the alert is read out.
    alert.textContent = NOT_SAVED;
    controlOf(form).focus();
  });

  function reducedMotion() {
    return matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  document.body.addEventListener("htmx:load", (event) => {
    const note = event.detail.elt.querySelector?.("[data-field-saved]");
    if (!note) return;
    setTimeout(() => {
      if (reducedMotion()) {
        note.hidden = true;
        return;
      }
      note.style.transition = `opacity ${FADE_MS}ms ease-out`;
      note.style.opacity = "0";
      setTimeout(() => {
        note.hidden = true;
      }, FADE_MS);
    }, SAVED_NOTE_MS);
  });
})();
