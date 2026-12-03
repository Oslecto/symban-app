// Approval options in the modal's wait box (K269.2, option A): the send
// button says what it sends ("Send B", "Send 2 choices") and is disabled
// with nothing checked. Without JS it reads "Send A" / "Send 1 choice", as
// first rendered, and the server refuses an empty choice in place.
// `changed` (K381) tells tasks/live.js the person is choosing.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.Choices = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // The button's label for the checked keys, in option order.
  function sendLabel(keys, multiple) {
    if (!keys.length) return "Send";
    if (!multiple) return "Send " + keys[0];
    return "Send " + keys.length + (keys.length === 1 ? " choice" : " choices");
  }

  function update(fieldset) {
    const button = fieldset.form?.querySelector("[data-choice-send]");
    if (!button) return;
    const keys = [...fieldset.querySelectorAll("input:checked")].map((input) => input.value);
    button.textContent = sendLabel(keys, fieldset.hasAttribute("data-multiple"));
    button.disabled = keys.length === 0;
  }

  if (typeof document !== "undefined") {
    // Delegated: the modal arrives by htmx after this script ran.
    document.addEventListener("change", (event) => {
      const fieldset = event.target.closest?.("[data-choices]");
      if (fieldset) update(fieldset);
    });
  }

  // K381: an option checked or unchecked and not sent yet. `defaultChecked`
  // is the server's `checked` attribute; a re-read of the wait box would put
  // it back, so tasks/live.js holds the box while this is true.
  function changed(root) {
    return [...root.querySelectorAll("input[type=checkbox], input[type=radio]")].some(
      (input) => input.checked !== input.defaultChecked,
    );
  }

  return { sendLabel, changed };
});
