// The public home's motion (K253, Design's v1 "Product first" with the loop
// of v3). Everything is local to the page: the example board never calls the
// server.
//
// - Example board: Approve moves the waiting card to Done. The card leaves
//   in 200ms (ease-in) and arrives in 300ms with a 450ms highlight (CSS,
//   .hb-leave/.hb-arrive); instant with prefers-reduced-motion. The columns
//   never change height (K271): Done keeps an invisible slot the size of the
//   approved card, which the card takes, and the columns keep the height
//   they had before the move, so neither the board nor the page under it
//   jumps.
// - "Watch the 30-second tour": shows the video where the board was and
//   plays it (the person's click, so it may play the sound too); "Back to the
//   example board" undoes it. Without JS both are on the page and the link
//   just jumps to the video.
// - The loop in "How it works" lights one step every 1.8s, pausable, and
//   stops while the tab is hidden; with reduced motion every step stays lit
//   and nothing moves.
(function () {
  "use strict";

  const STEP_MS = 1800;

  // The step after `current` in a loop of `total` steps.
  function nextStep(current, total) {
    return (current + 1) % total;
  }

  if (typeof module !== "undefined") {
    module.exports = { nextStep };
    return;
  }

  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function approve(board) {
    const card = board.querySelector("[data-ask-card]");
    const done = board.querySelector("[data-done]");
    const cols = board.querySelector(".hb-cols");
    cols.style.minHeight = cols.offsetHeight + "px";
    const note = document.createElement("span");
    note.className = "hb-done-note";
    note.textContent = "Approved by you";
    card.querySelector("[data-ask]").replaceWith(note);
    card.classList.remove("hb-waiting");
    card.querySelector("[data-st]").textContent = "working";
    card.querySelector(".hb-dot").parentElement.className = "hb-agent st-working";

    function arrive() {
      card.classList.remove("hb-leave");
      done.querySelector("[data-slot]").remove();
      done.querySelector("[data-cards]").prepend(card);
      board.querySelector("[data-n-doing]").textContent = "1";
      board.querySelector("[data-n-done]").textContent = "3";
      if (!reduce) card.classList.add("hb-arrive");
      card.focus({ preventScroll: true });
      board.querySelector("[data-board-status]").textContent =
        "Approved. The card moved to Done.";
    }
    if (reduce) {
      arrive();
      return;
    }
    card.classList.add("hb-leave");
    setTimeout(arrive, 200);
  }

  document.querySelectorAll("[data-board]").forEach((board) => {
    const button = board.querySelector("[data-approve]");
    button.addEventListener("click", () => approve(board), { once: true });
  });

  const stage = document.querySelector("[data-stage]");
  if (stage) {
    const video = document.getElementById("tour");
    document.querySelectorAll("[data-play-tour]").forEach((link) => {
      link.addEventListener("click", (event) => {
        event.preventDefault();
        stage.dataset.playing = "";
        video.focus();
        video.play();
      });
    });
    stage.querySelector("[data-board-back]").addEventListener("click", () => {
      video.pause();
      delete stage.dataset.playing;
      stage.querySelector("[data-board]").focus();
    });
  }

  const loop = document.querySelector("[data-loop]");
  if (loop) {
    const flows = Array.from(loop.querySelectorAll("[data-flow]"));
    const toggle = loop.querySelector("[data-loop-toggle]");
    let current = 0;
    let timer = null;
    let paused = false;

    function show(step) {
      flows.forEach((flow, index) => flow.classList.toggle("hb-on", index === step));
    }
    function start() {
      if (timer) return;
      timer = setInterval(() => {
        current = nextStep(current, flows.length);
        show(current);
      }, STEP_MS);
    }
    function stop() {
      clearInterval(timer);
      timer = null;
    }

    if (reduce) {
      flows.forEach((flow) => flow.classList.add("hb-on"));
      toggle.hidden = true;
    } else {
      show(current);
      start();
      toggle.addEventListener("click", () => {
        paused = !paused;
        toggle.textContent = paused ? "Play" : "Pause";
        if (paused) stop();
        else start();
      });
      document.addEventListener("visibilitychange", () => {
        if (document.hidden) stop();
        else if (!paused) start();
      });
    }
  }
})();
