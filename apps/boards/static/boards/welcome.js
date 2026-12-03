// The onboarding assistant (K189, boards/welcome/*.html). Each screen is its
// own page, so the focus goes to its <h1> and a screen reader starts at the
// question. A screen reached from another one slides in; the first one does
// not, and app.css drops the motion for prefers-reduced-motion.
// "Make a board myself": picking a kind of work puts its board name in the
// name field until the person types their own. Without JS the field keeps
// what it had, and the person types the name.
// Wrapped in a block: classic scripts share one global scope.
(function () {
  "use strict";
  const title = document.getElementById("wl-title");
  if (title) {
    const fromStep =
      document.referrer !== "" &&
      new URL(document.referrer).pathname.startsWith("/boards/welcome/");
    if (fromStep) title.closest(".wl").classList.add("wl-enter");
    const invalid = document.querySelector('.wl [aria-invalid="true"]');
    (invalid ?? title).focus({ preventScroll: true });
  }
  const name = document.getElementById("wl-name");
  if (name) {
    let typed = false;
    name.addEventListener("input", () => {
      typed = true;
    });
    document.addEventListener("change", (event) => {
      if (event.target.name !== "area" || typed) return;
      name.value = event.target.dataset.boardName;
    });
  }
})();
