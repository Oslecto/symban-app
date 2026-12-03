// Account → Notifications (K232.1, accounts/_notifications.html). The
// choice is the person's (saved on the server, so it follows them); the
// permission is this browser's. The browser is asked for permission only
// when the person ticks "Browser notifications" or presses "Allow in this
// browser", never on load. The choice is saved only once the browser says
// yes; a refusal leaves it off and says how to undo the block. Unticking
// saves "off" and asks the browser nothing.
//
// The form posts both values (hidden inputs), so saving one keeps the
// other. "Play a sound" and "Test sound" stand on their own (K238.2): the
// chime needs no browser notification, nor a browser that has them. A save swaps the whole section (htmx), and htmx:load
// renders the new one for this browser.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.AccountNotifications = api;
  if (typeof document !== "undefined") api.wire(document);
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // What the section says in this browser. `on` is the saved choice.
  function deviceState({ on, supported, permission }) {
    if (!supported) return "unsupported";
    if (!on) return "off";
    if (permission === "granted") return "on";
    if (permission === "denied") return "blocked";
    return "pending";
  }

  function supported() {
    return typeof window !== "undefined" && "Notification" in window;
  }

  function parts(section) {
    const one = (name) => section.querySelector(`[data-notify-${name}]`);
    return {
      form: one("form"),
      browser: one("browser"),
      sound: one("sound"),
      test: one("test"),
      browserValue: one("browser-value"),
      soundValue: one("sound-value"),
      noJs: one("nojs"),
      messages: section.querySelectorAll("[data-notify-msg]"),
    };
  }

  function show(section, state) {
    parts(section).messages.forEach((message) => {
      message.hidden = message.dataset.notifyMsg !== state;
    });
  }

  function render(section) {
    const p = parts(section);
    const on = p.browserValue.value === "1";
    const state = deviceState({
      on,
      supported: supported(),
      permission: supported() ? window.Notification.permission : "default",
    });
    p.noJs.hidden = true;
    p.form.hidden = false;
    p.browser.disabled = state === "unsupported";
    show(section, state);
  }

  function save(section, browserOn, soundOn) {
    const p = parts(section);
    p.browserValue.value = browserOn ? "1" : "0";
    p.soundValue.value = soundOn ? "1" : "0";
    window.htmx.trigger(p.form, "notify-save");
  }

  function ask(section, onGranted) {
    window.SymbanChime?.unlock();
    window.Notification.requestPermission().then((answer) => {
      if (answer === "granted") onGranted();
      // Closing the prompt ("default") is not a refusal: say nothing.
      else if (answer === "denied") show(section, "blocked");
    });
  }

  function onBrowserChange(section, checkbox) {
    const soundOn = parts(section).soundValue.value === "1";
    if (!checkbox.checked) {
      save(section, false, soundOn);
      return;
    }
    // Stays unticked until the browser says yes.
    checkbox.checked = false;
    ask(section, () => save(section, true, soundOn));
  }

  function wire(doc) {
    const sectionOf = (element) => element.closest?.("#notifications");
    doc.addEventListener("change", (event) => {
      const section = sectionOf(event.target);
      if (!section) return;
      if (event.target.matches("[data-notify-browser]")) onBrowserChange(section, event.target);
      if (event.target.matches("[data-notify-sound]")) {
        save(section, parts(section).browserValue.value === "1", event.target.checked);
      }
    });
    doc.addEventListener("click", (event) => {
      const section = sectionOf(event.target);
      if (!section) return;
      if (event.target.closest("[data-notify-allow]")) ask(section, () => render(section));
      if (event.target.closest("[data-notify-test]")) window.SymbanChime?.play();
    });
    const renderIn = (root) => {
      const section = root.querySelector?.("#notifications") || sectionOf(root);
      if (section) render(section);
    };
    doc.addEventListener("DOMContentLoaded", () => renderIn(doc));
    doc.addEventListener("htmx:load", (event) => renderIn(event.detail.elt));
  }

  return { deviceState, wire };
});
