// Who is on a card (K219.4, approval #207 option 6A): a balloon with the
// name and status of the assignees where the card does not write them, its
// avatar stack ([data-assignee-row]) and the "+N" bubble. Each avatar
// carries its line in data-tip ("Design · Working"); "+N" carries the hidden
// ones, one per line. K240.2: data-tip-via holds whose connection runs a
// signalling agent ("via Rita Moraes"), one line per data-tip line, shown
// lighter under it.
//
// Mouse: one avatar's line after 300 ms (at once while a balloon shows).
// Keyboard: focusing the card's link lists everyone after 600 ms, with no
// new tab stops. Touch (any click): a tap on the stack lists everyone and
// does not open the card (app.css lifts the stack above the link layer
// only under html[data-js]); a tap outside, Esc, scrolling or a blur
// closes it. The balloon is aria-hidden: screen readers already hear
// "Assignees: Design (working, via Rita Moraes)" in the card's hidden text.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.WhoTip = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const DUR = { hover: 300, focus: 600, leave: 80 };
  // Distance from the anchor, and the least room kept to the screen's edge.
  const GAP = 8;
  const EDGE = 12;

  // The entries of some [data-tip, data-tip-via] pairs; "+N" holds several,
  // one per line, its via lines in the same order (blank: none).
  function entriesOf(pairs) {
    return pairs.flatMap(([tip, via]) => {
      const vias = via ? String(via).split("\n") : [];
      return (tip ? String(tip).split("\n") : []).map((line, i) => ({ line, via: vias[i] || "" }));
    }).filter((entry) => entry.line);
  }

  // Centred 8px above the anchor, inside the screen; below it without room.
  function place(anchor, tip, viewportWidth) {
    const centred = anchor.left + anchor.width / 2 - tip.width / 2;
    const left = Math.min(Math.max(EDGE, centred), viewportWidth - tip.width - EDGE);
    const above = anchor.top - tip.height - GAP;
    return { left: Math.round(left), top: Math.round(above < GAP ? anchor.bottom + GAP : above) };
  }

  const api = { DUR, entriesOf, place };
  if (typeof document === "undefined") return api;

  document.documentElement.dataset.js = "";
  let balloon = null;
  let timer = null;
  let anchor = null;
  let pinned = null;

  function element() {
    if (!balloon) {
      balloon = document.createElement("div");
      balloon.className = "who-tip";
      balloon.setAttribute("aria-hidden", "true");
      document.body.appendChild(balloon);
    }
    return balloon;
  }

  const showing = () => Boolean(balloon && balloon.classList.contains("on"));

  function show(target, pairs) {
    const entries = entriesOf(pairs);
    if (!entries.length || !target.isConnected) return;
    const tip = element();
    const list = document.createElement("ul");
    for (const entry of entries) {
      const item = document.createElement("li");
      item.textContent = entry.line;
      if (entry.via) {
        const via = document.createElement("span");
        via.className = "via";
        via.textContent = entry.via;
        item.appendChild(via);
      }
      list.appendChild(item);
    }
    tip.replaceChildren(list);
    const at = place(
      target.getBoundingClientRect(),
      { width: tip.offsetWidth, height: tip.offsetHeight },
      document.documentElement.clientWidth,
    );
    tip.style.left = at.left + "px";
    tip.style.top = at.top + "px";
    anchor = target;
    tip.classList.add("on");
  }

  function hide() {
    clearTimeout(timer);
    timer = null;
    anchor = null;
    pinned = null;
    if (balloon) balloon.classList.remove("on");
  }

  function after(ms, run) {
    clearTimeout(timer);
    timer = setTimeout(run, ms);
  }

  const pairOf = (el) => [el.dataset.tip, el.dataset.tipVia];
  const everyone = (row) => [...row.querySelectorAll("[data-tip]")].map(pairOf);

  document.addEventListener("pointerover", (event) => {
    if (event.pointerType !== "mouse" || pinned) return;
    const avatar = event.target.closest?.("[data-card] [data-assignee-row] [data-tip]");
    if (avatar) after(showing() ? 0 : DUR.hover, () => show(avatar, [pairOf(avatar)]));
  });

  document.addEventListener("pointerout", (event) => {
    if (event.pointerType !== "mouse" || pinned) return;
    const row = event.target.closest?.("[data-card] [data-assignee-row]");
    if (row && !row.contains(event.relatedTarget)) after(DUR.leave, hide);
  });

  document.addEventListener("click", (event) => {
    const row = event.target.closest?.("[data-card] [data-assignee-row]");
    if (!row) {
      if (pinned) hide();
      return;
    }
    // The stack is not the card's link: a tap here only lists who is on it.
    event.preventDefault();
    if (pinned === row) {
      hide();
      return;
    }
    hide();
    show(row, everyone(row));
    pinned = row;
  });

  document.addEventListener("focusin", (event) => {
    const link = event.target.closest?.("[data-card] .card-link");
    if (!link || !link.matches(":focus-visible")) return;
    const row = link.closest("[data-card]").querySelector("[data-assignee-row]");
    if (!row) return;
    after(DUR.focus, () => {
      if (document.activeElement === link) show(row, everyone(row));
    });
  });

  document.addEventListener("focusout", (event) => {
    if (event.target.closest?.("[data-card] .card-link")) hide();
  });

  document.addEventListener("keydown", (event) => {
    // Esc also closes the modal or a menu: close the balloon, swallow nothing.
    if (event.key === "Escape" && (timer || showing())) hide();
  });

  document.addEventListener("scroll", () => showing() && hide(), { capture: true, passive: true });

  // The live board swaps cards in place: a balloon over a card that is gone
  // would point at nothing.
  document.body.addEventListener("htmx:afterSettle", () => {
    if (anchor && !anchor.isConnected) hide();
  });

  return api;
});
