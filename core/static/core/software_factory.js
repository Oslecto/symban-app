// The software factory landing's walk-through (K337, Design's v4). Local to
// the page: the example boards never call the server.
//
// Without this script the tabs stay hidden and each story is a plain ordered
// list of its steps (core/templates/core/software_factory.html says what the
// data-* on each step mean). With it, each story becomes an example board:
// the card sits in the step's column, Back / Next step / one dot per step
// move it, and a live region reads the step out. The Design step waits on
// the visitor with "Approve A"; once approved the card goes back to working
// for the rest of the story. The tabs follow the ARIA tabs pattern: one tab
// in the tab order, arrows, Home and End move between them.
// With prefers-reduced-motion the card does not slide in (CSS) and the board
// scrolls to the column without animation.
(function () {
  "use strict";

  function clampStep(index, total) {
    return Math.max(0, Math.min(total - 1, index));
  }

  function stepLabel(index, total) {
    return "Step " + (index + 1) + " of " + total;
  }

  // The tab a key moves to from `index`, or null for any other key.
  function tabAfter(index, key, total) {
    if (key === "ArrowRight") return (index + 1) % total;
    if (key === "ArrowLeft") return (index + total - 1) % total;
    if (key === "Home") return 0;
    if (key === "End") return total - 1;
    return null;
  }

  // What the card shows for a step: a question waits on the visitor until
  // they approve it, and then the agent is working again.
  function cardState(step, approved) {
    const asks = Boolean(step.ask);
    if (asks && approved) return { status: "working", ask: "", approved: true };
    return { status: step.status, ask: asks ? step.ask : "", approved: false };
  }

  if (typeof module !== "undefined") {
    module.exports = { clampStep, stepLabel, tabAfter, cardState };
    return;
  }

  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }

  function agentChip(step, status) {
    if (!step.initials) return el("span", "hb-agent", "Opened by the " + step.agent.toLowerCase());
    const chip = el("span", "hb-agent st-" + status);
    const face = el("i", "hb-face sf-face", step.initials);
    face.style.background = "var(--agent-" + step.color + ")";
    face.setAttribute("aria-hidden", "true");
    const dot = el("span", "hb-dot");
    dot.setAttribute("aria-hidden", "true");
    chip.append(face, step.agent + " ", dot, status);
    return chip;
  }

  function buildCard(key, step, approved, onApprove) {
    const state = cardState(step, approved);
    const card = el("div", "hb-card sf-card" + (state.ask ? " hb-waiting" : ""));
    card.append(el("span", "sf-key", key), el("span", "", step.title));
    if (state.ask) {
      const ask = el("div", "hb-ask");
      const button = el("button", "hb-approve", "Approve A");
      button.type = "button";
      button.addEventListener("click", onApprove);
      ask.append(el("b", "", "Waiting on you"), state.ask, button);
      card.append(ask);
    }
    if (state.approved) card.append(el("span", "hb-done-note", "Approved by you"));
    if (step.human) card.append(el("span", "sf-gate", step.human));
    if (step.done) card.append(el("span", "hb-done-note", step.done));
    const meta = el("div", "hb-meta");
    meta.append(agentChip(step, state.status));
    card.append(meta);
    return card;
  }

  function setupStory(story) {
    const key = story.dataset.key;
    const list = story.querySelector("[data-steps]");
    const items = Array.from(list.children);
    const steps = items.map((li) => ({ ...li.dataset, heading: li.querySelector("h4").textContent }));
    let current = 0;
    let approved = false;

    story.classList.add("sf-js");
    story.querySelector(".sf-story-title").classList.add("sr-only");

    const board = el("div", "hb-board sf-board");
    board.setAttribute("role", "group");
    board.setAttribute("aria-label", "Example board: " + story.dataset.boardName);
    const bar = el("div", "hb-bar");
    const hint = el("span", "sf-hint", "Example card");
    hint.setAttribute("aria-hidden", "true");
    bar.append(el("span", "", story.dataset.boardName), hint);
    const cols = el("div", "sf-cols");
    cols.tabIndex = 0;
    cols.setAttribute("aria-label", "Board columns, scrolls sideways");
    const columns = story.dataset.cols.split("|").map((name) => {
      const col = el("div", "hb-col sf-col");
      const body = el("div", "hb-cards");
      col.append(el("p", "hb-col-title", name), body);
      cols.append(col);
      return { col, body };
    });
    board.append(bar, cols);

    const prev = el("button", "home-btn", "Back");
    const next = el("button", "home-btn home-btn-primary", "Next step");
    prev.type = next.type = "button";
    const count = el("span", "sf-count");
    const controls = el("div", "sf-ctrl");
    controls.append(prev, count, next);
    const dots = el("div", "sf-dots");
    const dotButtons = steps.map((step, index) => {
      const dot = el("button");
      dot.type = "button";
      dot.setAttribute("aria-label", "Step " + (index + 1) + ": " + step.heading);
      dot.addEventListener("click", () => go(index));
      dots.append(dot);
      return dot;
    });
    const live = el("p", "sr-only");
    live.setAttribute("role", "status");

    const narration = el("div", "sf-narration");
    narration.append(list, controls, dots, live);
    const stage = el("div", "sf-stage");
    stage.append(board, narration);
    story.append(stage);

    function approve() {
      approved = true;
      go(current, false);
      live.textContent = "Approved. Design is working again.";
      next.focus();
    }

    function go(index, announce) {
      current = clampStep(index, steps.length);
      const step = steps[current];
      items.forEach((li, i) => li.classList.toggle("sf-on", i === current));
      dotButtons.forEach((dot, i) => dot.setAttribute("aria-current", i === current ? "step" : "false"));
      columns.forEach(({ col, body }) => {
        col.classList.remove("sf-here");
        body.replaceChildren();
      });
      const { col, body } = columns[Number(step.col)];
      col.classList.add("sf-here");
      body.append(buildCard(key, step, approved, approve));
      cols.scrollTo({
        left: col.offsetLeft - (cols.clientWidth - col.offsetWidth) / 2,
        behavior: reduce ? "auto" : "smooth",
      });
      count.textContent = stepLabel(current, steps.length);
      prev.disabled = current === 0;
      next.disabled = current === steps.length - 1;
      if (announce !== false) live.textContent = stepLabel(current, steps.length) + ": " + step.heading;
    }

    prev.addEventListener("click", () => go(current - 1));
    next.addEventListener("click", () => go(current + 1));
    go(0, false);
  }

  document.querySelectorAll("[data-story]").forEach(setupStory);

  const tablist = document.querySelector("[data-tabs]");
  if (!tablist) return;
  const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));

  function select(index, focus) {
    tabs.forEach((tab, i) => {
      const on = i === index;
      tab.setAttribute("aria-selected", String(on));
      tab.tabIndex = on ? 0 : -1;
      document.getElementById(tab.getAttribute("aria-controls")).hidden = !on;
    });
    if (focus) tabs[index].focus();
  }

  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => select(index, false));
    tab.addEventListener("keydown", (event) => {
      const target = tabAfter(index, event.key, tabs.length);
      if (target === null) return;
      event.preventDefault();
      select(target, true);
    });
  });
  tablist.hidden = false;
  select(0, false);
})();
