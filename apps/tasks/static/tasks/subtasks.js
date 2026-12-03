// A parent card's subtasks on the board (K54, tasks/_card_subtasks.html).
//
// The disclosure: a button with aria-expanded and aria-controls, the list
// `hidden` until opened. The board re-renders itself on every change
// (tasks/live.js), so the open parents are remembered here and opened again
// on the new content; live.js keeps focus on the button (data-live-key).
// No animation, so nothing to reduce for prefers-reduced-motion.
//
// "Move to <column>" posts with htmx and gets 204: the board is asked for
// the news at once (board:refresh) instead of at the next live signal, and
// focus moves off the button that is about to go.
// A block: classic scripts share one global scope.
(function () {
  "use strict";
  const open = new Set();

  function show(button, expanded) {
    button.setAttribute("aria-expanded", String(expanded));
    const panel = document.getElementById(button.getAttribute("aria-controls"));
    if (panel) panel.hidden = !expanded;
  }

  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-subtasks-toggle]");
    if (!button) return;
    const expanded = button.getAttribute("aria-expanded") !== "true";
    const id = button.dataset.subtasksToggle;
    if (expanded) open.add(id);
    else open.delete(id);
    show(button, expanded);
  });

  htmx.onLoad((root) => {
    root.querySelectorAll("[data-subtasks-toggle]").forEach((button) => {
      if (open.has(button.dataset.subtasksToggle)) show(button, true);
    });
  });

  // The button goes away with the move, so focus would fall to <body>: it goes
  // to the parent's card link on the board (live.js keeps it there through the
  // swap), or to "in column X" in the modal, whose name the re-read updates.
  function focusAfterMove(form) {
    const card = form.closest("article[data-task]");
    const target = card
      ? card.querySelector("[data-task-link]")
      : form.closest("#task-modal")?.querySelector('[data-focus="move-column"]');
    target?.focus();
  }

  document.body.addEventListener("htmx:afterRequest", (event) => {
    const form = event.detail.elt.closest("[data-board-refresh]");
    if (!form) return;
    // "Move to <last column>" of a parent blocked by a dependency (K212.2).
    if (event.detail.xhr.status === 409) window.showToast(event.detail.xhr.responseText);
    if (!event.detail.successful) return;
    focusAfterMove(form);
    document.dispatchEvent(new Event("board:refresh"));
  });
})();
