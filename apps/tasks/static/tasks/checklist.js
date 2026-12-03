// Clickable checklist in the task description (K34, tasks/_description_field.html).
// The renderer gives each box of the description (and only of it) an id
// (task-description-check-<n>) and its index and raw text as data; a click,
// or Space on a focused box, posts them with the new state to the field's
// data-checklist-url (the set_checklist_item use case, like the MCP tool).
// - The server is the source: the answer swaps the whole field, so the
//   editor's data-original follows. A 409 swaps in the latest version with
//   its alert (someone else changed the description; nothing was saved).
// - One request at a time: while one is in flight a click on another box is
//   cancelled (not `disabled`, which would drop keyboard focus), its item is
//   aria-busy and the Edit button aria-disabled.
// - Network error or 5xx: the box goes back and the field's alert says so.
// - After the swap, focus returns to the box with the same index, or to Edit.
// A block, not top-level declarations: classic scripts share one global scope.
(function () {
  "use strict";
  const BOXES = "#task-description-body input[type=checkbox][data-index]";
  const FAILED =
    "<span aria-hidden=\"true\">!</span><span><b>Couldn't save the checklist.</b> Check your connection and try again.</span>";
  // The click being saved: its box and index. In flight while its box is
  // still in the page; the answer's swap removes it, so the next click is
  // free at once (htmx:load, which puts focus back, comes a tick later).
  let pending = null;

  function inFlight() {
    return Boolean(pending?.box.isConnected);
  }

  function field() {
    return document.getElementById("task-description-field");
  }

  function setBusy(box, busy) {
    const edit = document.getElementById("task-description-edit");
    const body = document.getElementById("task-description-body");
    for (const element of [box.closest("li"), body]) {
      if (busy) element?.setAttribute("aria-busy", "true");
      else element?.removeAttribute("aria-busy");
    }
    if (busy) edit?.setAttribute("aria-disabled", "true");
    else edit?.removeAttribute("aria-disabled");
  }

  document.addEventListener("click", (event) => {
    const box = event.target.closest?.(BOXES);
    if (box && inFlight()) event.preventDefault();
  });

  document.addEventListener("change", (event) => {
    const box = event.target.closest?.(BOXES);
    if (!box || inFlight()) return;
    pending = { box, index: box.dataset.index };
    setBusy(box, true);
    document.getElementById("task-description-alert").innerHTML = "";
    const token = field().querySelector("[name=csrfmiddlewaretoken]").value;
    htmx.ajax("POST", field().dataset.checklistUrl, {
      source: box,
      target: "#task-description-field",
      swap: "outerHTML",
      values: {
        item: box.dataset.index,
        item_text: box.dataset.text,
        checked: box.checked ? "true" : "false",
      },
      headers: { "X-CSRFToken": token },
    }).catch(() => {
      // A request that never got an answer rejects this promise too; the
      // htmx:sendError listener below already put the box back and said so.
    });
  });

  function failed(event) {
    if (!pending || event.detail.elt !== pending.box) return;
    const { box } = pending;
    pending = null;
    box.checked = !box.checked;
    setBusy(box, false);
    document.getElementById("task-description-alert").innerHTML = FAILED;
  }

  document.body.addEventListener("htmx:responseError", failed);
  document.body.addEventListener("htmx:sendError", failed);

  // htmx:load fires on the new field; the old one (and the box) are gone.
  // Capture phase, so it runs before modal.js's own focus repair (which
  // would pick Edit where a click does not focus the box, as in Safari);
  // only when focus was lost, so a Tab made meanwhile is kept.
  document.addEventListener(
    "htmx:load",
    (event) => {
      // A click made right after the swap is in flight on the new field: not this one.
      if (!pending || inFlight() || event.detail.elt.id !== "task-description-field") return;
      const { index } = pending;
      pending = null;
      const lost = !document.activeElement || document.activeElement === document.body;
      const box = document.getElementById(`task-description-check-${index}`);
      if (lost) (box || document.getElementById("task-description-edit"))?.focus();
    },
    true,
  );
})();
