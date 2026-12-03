// The setup banner (K320, Design variant A): a strip under the top bar
// while no agent has written a card in the workspace
// (boards/_setup_banner.html). This script owns what is presentation only,
// with no MCP twin (ADR-001):
// - × hides it until the next browser session: sessionStorage per
//   workspace, no state on the server; focus goes to the board switcher;
// - the board's poll swaps it out of band (motion.js or htmx). When the
//   call to finish setting up becomes the green "first card" note, the
//   two crossfade in 150 ms (at once with reduced motion). The poll's
//   own announcement reads it out (#board-status, tasks/live.js).
//   Nothing moves on first load nor on ×.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.SetupBanner = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const DUR = { swap: 150 };
  const EASE = "ease-out";
  const DONE = "done";

  function storageKey(workspace) {
    return `symban:setup-banner:${workspace}`;
  }

  // Storage may be missing or throw (private mode, blocked site data): the
  // banner then shows, and × lasts until the page is reloaded.
  function isDismissed(storage, workspace) {
    try {
      return storage?.getItem(storageKey(workspace)) === "1";
    } catch (error) {
      console.warn(error);
      return false;
    }
  }

  function remember(storage, workspace) {
    try {
      storage?.setItem(storageKey(workspace), "1");
    } catch (error) {
      console.warn(error);
    }
  }

  // The done note is news, not the call the person dismissed: it shows.
  function shouldHide(stage, dismissed) {
    return stage !== DONE && dismissed;
  }

  // `before`: {stage, visible} of the banner the swap replaced, or null.
  function transition(before, stage, reduced) {
    if (before?.stage === stage) return "none";
    if (stage !== DONE || !before?.visible || reduced) return "instant";
    return "crossfade";
  }

  // --- The page --------------------------------------------------------
  function storageOf(doc) {
    try {
      return doc.defaultView?.sessionStorage ?? null;
    } catch (error) {
      console.warn(error);
      return null;
    }
  }

  function reducedIn(doc) {
    return Boolean(doc.defaultView?.matchMedia?.("(prefers-reduced-motion: reduce)").matches);
  }

  function box(doc) {
    return doc.getElementById("setup-banner");
  }

  function sync(doc) {
    const el = box(doc);
    if (!el) return;
    el.hidden = shouldHide(el.dataset.stage, isDismissed(storageOf(doc), el.dataset.workspace));
  }

  function read(doc) {
    const el = box(doc);
    if (!el) return null;
    return { stage: el.dataset.stage, visible: !el.hidden, node: el.firstElementChild?.cloneNode(true) };
  }

  // The old call fades out over the new note, which fades in.
  function crossfade(el, old) {
    const timing = { duration: DUR.swap, easing: EASE };
    const fresh = el.firstElementChild;
    old.setAttribute("aria-hidden", "true");
    old.inert = true;
    old.style.cssText = "position:absolute;inset:0;pointer-events:none";
    el.append(old);
    fresh?.animate?.([{ opacity: 0 }, { opacity: 1 }], timing);
    const anim = old.animate?.([{ opacity: 1 }, { opacity: 0 }], timing);
    if (!anim) return old.remove();
    anim.finished.then(
      () => old.remove(),
      () => old.remove(),
    );
  }

  function afterSwap(doc, before) {
    sync(doc);
    const el = box(doc);
    if (!el) return;
    const stage = el.dataset.stage;
    if (transition(before, stage, reducedIn(doc)) === "crossfade" && before.node) crossfade(el, before.node);
  }

  function dismiss(doc) {
    const el = box(doc);
    if (!el) return;
    remember(storageOf(doc), el.dataset.workspace);
    el.hidden = true;
    doc.querySelector("[data-switcher] > summary")?.focus({ preventScroll: true });
  }

  // Both swap paths (tasks/motion.js and htmx) replace #setup-banner
  // whole, so a watch on its parent sees every new one.
  function watch(doc) {
    const parent = box(doc)?.parentNode;
    const View = doc.defaultView?.MutationObserver;
    if (!parent || !View) return;
    let last = read(doc);
    new View(() => {
      const el = box(doc);
      if (!el || el.dataset.seen) return;
      el.dataset.seen = "1";
      afterSwap(doc, last);
      last = read(doc);
    }).observe(parent, { childList: true });
    box(doc).dataset.seen = "1";
  }

  function boot(doc) {
    sync(doc);
    doc.addEventListener("click", (event) => {
      if (event.target.closest?.("[data-setup-dismiss]")) dismiss(doc);
    });
    watch(doc);
  }

  if (typeof document !== "undefined" && document.getElementById?.("setup-banner")) {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => boot(document));
    else boot(document);
  }

  return { DUR, EASE, storageKey, isDismissed, remember, shouldHide, transition };
});
