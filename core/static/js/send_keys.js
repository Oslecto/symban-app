// The send shortcut of every multi-line box (K362, Design on K362, comment
// 18652, option A approved by the owner on request 368): Cmd+Enter on a Mac,
// Ctrl+Enter elsewhere, posts or saves; Enter and Shift+Enter are line
// breaks. Both modifiers keep sending on every platform, as before; only the
// hint changes. On a Mac it read "Ctrl+Enter", and in Firefox for Mac
// Ctrl+Enter is a right click (the context menu opens).
//
// - Hint: the server renders `<span data-send-keys>Ctrl+Enter</span>`; on an
//   Apple platform this script writes "⌘ Enter" into it, at load and in
//   every htmx swap (the task modal arrives by htmx).
// - Keys: in a form[data-send-shortcut], the send keys click its
//   [data-send-shortcut-button] (or submit it with its default button): the
//   same submit a click makes, so htmx, sending.js and drafts.js see no
//   difference.
//   The approval answer's button is the main one (Approve, Send A), with
//   the note (option A, request 371). The description (tasks/inline_edit.js)
//   keeps its own save, which skips an unchanged text, and asks isSendKey.
// - The @ list (tasks/mentions.js) listens in the capture phase: with it
//   open, a plain Enter or Tab picks a person and never reaches here; the
//   send keys close it and send.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.SendKeys = api;
  if (typeof document !== "undefined") api.start(document);
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const APPLE = /Mac|iPhone|iPad|iPod/;

  // Firefox and Safari have no userAgentData; an iPad may say "MacIntel".
  function isApple(nav) {
    const platform = nav.userAgentData?.platform;
    if (platform) return platform === "macOS" || platform === "iOS";
    if (nav.platform) return APPLE.test(nav.platform);
    return APPLE.test(nav.userAgent ?? "");
  }

  function label(apple) {
    return apple ? "⌘ Enter" : "Ctrl+Enter";
  }

  // An Enter that ends an IME composition (Japanese, Chinese) picks text;
  // a held key repeats its keydown, and only the first one sends.
  function isSendKey(event) {
    return (
      event.key === "Enter" &&
      (event.ctrlKey || event.metaKey) &&
      !event.isComposing &&
      !event.repeat
    );
  }

  function relabel(root, text) {
    const hints = [...root.querySelectorAll("[data-send-keys]")];
    if (root.matches?.("[data-send-keys]")) hints.push(root);
    for (const hint of hints) hint.textContent = text;
  }

  function start(doc) {
    const text = label(isApple(doc.defaultView.navigator));
    const run = () => relabel(doc, text);
    if (doc.readyState === "loading") doc.addEventListener("DOMContentLoaded", run);
    else run();
    doc.addEventListener("htmx:load", (event) => relabel(event.detail.elt, text));

    doc.addEventListener("keydown", (event) => {
      if (!isSendKey(event)) return;
      const form = event.target.closest?.("form[data-send-shortcut]");
      if (!form) return;
      event.preventDefault();
      // A click, not requestSubmit(button): htmx 2.0 takes the button's value
      // from the last button clicked and ignores the submitter (as
      // tasks/sending.js's retry). A disabled button (no choice checked,
      // tasks/choices.js) ignores the click, as it ignores the pointer.
      const button = form.querySelector("[data-send-shortcut-button]");
      if (button) button.click();
      else form.requestSubmit();
    });
  }

  return { isApple, label, isSendKey, start };
});
