// '+ Add task' is a <details data-menu data-add-task>: it opens without JS,
// and core/static/js/menu.js closes it on Esc (focus back on '+ Add task')
// and on a click elsewhere (focus stays where the click went). This moves
// focus into the title field when it opens, and closes it with focus back on
// '+ Add task' on Cancel and after a task is added (K83). app.css hides the
// summary while open, only under html[data-js], set here.
// A block: classic scripts share one global scope.
(function () {
  "use strict";
  document.documentElement.dataset.js = "";

  function close(details) {
    details.open = false;
    details.querySelector("summary").focus();
  }

  // `toggle` does not bubble, hence the capture listener.
  document.addEventListener(
    "toggle",
    (event) => {
      const details = event.target;
      if (details.matches("details[data-add-task]") && details.open) {
        details.querySelector("input[name=title]")?.focus();
      }
    },
    true,
  );

  document.addEventListener("click", (event) => {
    const cancel = event.target.closest("[data-add-task-cancel]");
    if (cancel) close(cancel.closest("details[data-add-task]"));
  });

  // htmx:load fires on the fresh form (the swapped-out one is detached, so
  // its own events never reach the page). A 422 form has no marker and stays
  // open with its error.
  document.body.addEventListener("htmx:load", (event) => {
    const form = event.target;
    if (!form.matches("form[data-task-created]")) return;
    form.removeAttribute("data-task-created");
    close(form.closest("details[data-add-task]"));
  });
})();
