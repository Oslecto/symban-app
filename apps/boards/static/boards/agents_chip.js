// The agents chip (K180, Design v2 approved in request 161) next to
// Waiting on you (boards/_agents_chip.html). Since K336 it is always on
// screen: neutral while agents attend the board, amber while nobody does.
// This script owns what is presentation only, with no MCP twin (ADR-001):
// - the popover: the chip toggles it, Esc and a click outside close it
//   (Esc and Dismiss give focus back to the chip);
// - Dismiss / Later: kept in localStorage per board under the episode's key
//   (reason + since); the chip stays and turns neutral (data-dismissed)
//   until a new episode colours it again (K336, decision 2A);
// - a board created from the form opens the popover once, 300 ms after
//   load, without moving focus (data-auto-open);
// - motion, asked by tasks/motion.js after a live swap: the chip crossfades
//   its words in 150 ms on a new state and moves its colours from the old
//   ones in 220 ms; the popover opens in 180 ms. Never on first load, a
//   reconnect or a hidden tab (motion.js says so), nor on Dismiss, nor
//   when only the time in its words changes; none with reduced motion.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.AgentsChip = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const DUR = { swap: 150, tone: 220, pop: 180, autoOpen: 300 };
  const EASE = { enter: "cubic-bezier(.2,.8,.2,1)", swap: "ease-out" };

  function storageKey(board) {
    return `symban:agents-chip:${board}`;
  }

  // Storage may be missing or throw (private mode, blocked site data): the
  // chip then shows, and a Dismiss lasts until the page is reloaded.
  function isDismissed(storage, board, key) {
    if (!key) return false;
    try {
      return storage?.getItem(storageKey(board)) === key;
    } catch (error) {
      console.warn(error);
      return false;
    }
  }

  function remember(storage, board, key) {
    try {
      storage?.setItem(storageKey(board), key);
    } catch (error) {
      console.warn(error);
    }
  }

  // What a swap did to the chip on screen. `before`/`after`: {state} as
  // read from the page.
  function change(before, after) {
    return before && after && before.state !== after.state ? "swap" : "none";
  }

  const MOTION = {
    swap: { keyframes: [{ opacity: 0 }, { opacity: 1 }], options: { duration: DUR.swap, easing: EASE.swap } },
    pop: {
      keyframes: [
        { opacity: 0, transform: "scale(.98)" },
        { opacity: 1, transform: "none" },
      ],
      options: { duration: DUR.pop, easing: EASE.enter },
    },
  };

  function motionFor(kind, animate, reduced) {
    if (!animate || reduced) return null;
    return MOTION[kind] || null;
  }

  // --- The page --------------------------------------------------------
  function storageOf(doc) {
    try {
      return doc.defaultView?.localStorage ?? null;
    } catch (error) {
      console.warn(error);
      return null;
    }
  }

  function reducedIn(doc) {
    const view = doc.defaultView;
    return Boolean(view?.matchMedia?.("(prefers-reduced-motion: reduce)").matches);
  }

  function container(doc) {
    return doc.getElementById("agents-chip");
  }

  function popover(doc) {
    return doc.getElementById("agents-pop");
  }

  function button(doc) {
    return doc.getElementById("agents-chip-button");
  }

  // Turns neutral the chip the viewer dismissed for this episode.
  function sync(doc) {
    const box = container(doc);
    if (!box) return;
    if (isDismissed(storageOf(doc), box.dataset.board, box.dataset.dismissKey)) box.dataset.dismissed = "";
    else delete box.dataset.dismissed;
  }

  function play(el, kind, animate, doc) {
    const motion = motionFor(kind, animate, reducedIn(doc));
    if (!el || !motion || typeof el.animate !== "function") return null;
    return el.animate(motion.keyframes, motion.options);
  }

  function setOpen(doc, open, animate) {
    const pop = popover(doc);
    const chip = button(doc);
    if (!pop || !chip) return;
    pop.hidden = !open;
    chip.setAttribute("aria-expanded", String(open));
    if (open) {
      pop.style.transformOrigin = "top right";
      play(pop, "pop", animate, doc);
    }
  }

  function isOpen(doc) {
    const pop = popover(doc);
    return Boolean(pop && !pop.hidden);
  }

  // The chip's colours as painted (app.css), null where they cannot be read.
  function colorsOf(doc) {
    const chip = button(doc);
    const style = chip && doc.defaultView?.getComputedStyle?.(chip);
    if (!style) return null;
    const { backgroundColor, borderColor, color } = style;
    return { backgroundColor, borderColor, color };
  }

  function sameColors(a, b) {
    return a.backgroundColor === b.backgroundColor && a.borderColor === b.borderColor && a.color === b.color;
  }

  // The swap replaced the button: replay the move from its old colours.
  function playTone(doc, from, animate) {
    const to = colorsOf(doc);
    const chip = button(doc);
    if (!from || !to || sameColors(from, to) || !animate || reducedIn(doc)) return;
    if (typeof chip.animate !== "function") return;
    chip.animate([from, to], { duration: DUR.tone, easing: EASE.swap });
  }

  // The chip as it is before a live swap, for afterSwap.
  function read(doc) {
    const box = container(doc);
    if (!box) return null;
    const active = doc.activeElement;
    return {
      state: box.dataset.state || "",
      open: isOpen(doc),
      focusId: active && box.contains(active) && active.id ? active.id : "",
      colors: colorsOf(doc),
    };
  }

  // After the board's poll swapped the chip in out of band: neutral if
  // dismissed, keep the popover open and the focus where they were, and
  // play what changed when `animate` (motion.js: someone else's change,
  // outside the quiet window).
  function afterSwap(doc, before, animate) {
    sync(doc);
    const box = container(doc);
    if (!box) return;
    if (change(before, read(doc)) === "swap") play(box.querySelector("[data-agents-chip-label]"), "swap", animate, doc);
    playTone(doc, before?.colors, animate);
    if (before?.open) setOpen(doc, true, false);
    if (before?.focusId) doc.getElementById(before.focusId)?.focus({ preventScroll: true });
  }

  function dismiss(doc) {
    const box = container(doc);
    if (!box) return;
    const hadFocus = box.contains(doc.activeElement);
    remember(storageOf(doc), box.dataset.board, box.dataset.dismissKey);
    setOpen(doc, false, false);
    sync(doc);
    if (hadFocus) button(doc)?.focus({ preventScroll: true });
  }

  function onClick(event) {
    const doc = event.target.ownerDocument;
    if (event.target.closest("[data-agents-chip-button]")) return setOpen(doc, !isOpen(doc), true);
    if (event.target.closest("[data-agents-dismiss]")) return dismiss(doc);
    // A card's key or "Keep it running" (K196) opens a modal; the popover is done.
    if (event.target.closest("[data-agents-card], [data-keep-running]")) return setOpen(doc, false, false);
    if (isOpen(doc) && !event.target.closest("#agents-pop")) setOpen(doc, false, false);
  }

  function onKeydown(event) {
    const doc = event.target.ownerDocument || event.target;
    if (event.key !== "Escape" || !isOpen(doc)) return;
    const hadFocus = container(doc)?.contains(doc.activeElement);
    setOpen(doc, false, false);
    if (hadFocus) button(doc)?.focus();
  }

  // A board created from the form: open once, without taking focus.
  function autoOpen(doc, schedule) {
    const box = container(doc);
    if (!box || !("autoOpen" in box.dataset) || "dismissed" in box.dataset) return;
    delete box.dataset.autoOpen;
    schedule(() => {
      // On screen, not only unhidden: the setup banner (K320) hides the
      // "Agents off" chip by CSS, and a popover opened unseen would show up
      // when the banner is dismissed.
      const shown = box.checkVisibility?.() ?? true;
      if (box.isConnected && shown) setOpen(doc, true, true);
    }, DUR.autoOpen);
  }

  function boot(doc) {
    sync(doc);
    doc.addEventListener("click", onClick);
    doc.addEventListener("keydown", onKeydown);
    // A swap without motion.js (htmx's own) still honours a Dismiss.
    doc.defaultView?.htmx?.onLoad(() => sync(doc));
    autoOpen(doc, (fn, ms) => setTimeout(fn, ms));
  }

  if (typeof document !== "undefined" && document.getElementById?.("agents-chip")) {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => boot(document));
    else boot(document);
  }

  return {
    DUR,
    EASE,
    storageKey,
    isDismissed,
    remember,
    change,
    motionFor,
    read,
    sync,
    afterSwap,
    dismiss,
    autoOpen,
  };
});
