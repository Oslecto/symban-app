// K408: the board's context strip scrolls sideways, which would clip a
// panel inside it, so the access note's full text is a native popover in
// the top layer (boards/_access_note.html). The browser opens and closes it
// (its button, Esc, a click outside); this only places it under the button.
(function () {
  "use strict";
  document.addEventListener(
    "beforetoggle",
    (event) => {
      const pop = event.target;
      if (event.newState !== "open" || !pop.matches?.("[data-strip-pop]")) return;
      const button = document.querySelector(`[popovertarget="${pop.id}"]`);
      if (!button) return;
      const box = button.getBoundingClientRect();
      pop.style.setProperty("--pop-top", `${Math.round(box.bottom + 6)}px`);
      pop.style.setProperty("--pop-left", `${Math.round(box.left)}px`);
    },
    // Before it shows, so it never paints elsewhere first; the event does
    // not bubble: catch it on the way down.
    true,
  );
})();
