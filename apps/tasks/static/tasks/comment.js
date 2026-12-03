// The task modal's comment box (#18, tasks/_comment_form.html). Its send
// keys live in js/send_keys.js (K362). htmx does the post; modal.js puts
// focus back in the fresh box and the live region says "Comment posted.".

// After a post, the fresh box comes back with `data-posted` and the timeline
// out of band. Keeping focus in the box scrolls only the box into view, so a
// long new comment can sit above the fold: show it too. scrollIntoView never
// moves focus, and "nearest" scrolls only as far as needed. This listener
// runs after modal.js's focus fix (script order in boards/board.html).
(function () {
  "use strict";
  document.body.addEventListener("htmx:load", (event) => {
    if (!event.detail.elt.matches?.("form[data-comment-form][data-posted]")) return;
    document.querySelector("#task-timeline > li:last-child")?.scrollIntoView({ block: "nearest" });
  });
})();
