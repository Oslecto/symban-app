// "+ Add field filter" in the board's Filter menu (K276.2, option B): the
// field list, then the field's form, then Apply. The server renders every
// step (boards/_label_filter.html); this shows one at a time, keeps only
// the chosen condition's inputs enabled, enables Apply once the condition
// is complete, and sends the canonical query (the radio f.<key> is dropped
// when the inputs carry the condition). Without it the form still lands on
// the canonical URL: the board redirects.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.FieldFilter = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // The conditions whose value is in their own inputs, not in f.<key>.
  const WITH_INPUTS = new Set(["in", "has", "range"]);

  // Whether a condition can be applied: `state` is what its inputs hold.
  function ready(condition, state) {
    if (condition === "set" || condition === "empty") return true;
    if (condition === "in") return state.checked > 0;
    if (condition === "has") return state.text.trim() !== "";
    if (condition === "range") return state.min.trim() !== "" || state.max.trim() !== "";
    return false;
  }

  // The radio's own parameter goes only when it is the condition itself.
  function dropsRadio(condition) {
    return WITH_INPUTS.has(condition);
  }

  if (typeof document === "undefined") return { ready, dropsRadio };

  function panel() {
    return document.querySelector("#board-filter .filter-panel");
  }

  function chosen(form) {
    return form.querySelector('input[type="radio"]:checked')?.value || "";
  }

  function state(form) {
    const value = (selector) => form.querySelector(selector)?.value || "";
    return {
      checked: form.querySelectorAll('[data-field-detail="in"] input:checked').length,
      text: value('[data-field-detail="has"] input'),
      min: value('[data-field-detail="range"] input[name$=".min"]'),
      max: value('[data-field-detail="range"] input[name$=".max"]'),
    };
  }

  function sync(form) {
    const condition = chosen(form);
    for (const detail of form.querySelectorAll("[data-field-detail]")) {
      const off = detail.dataset.fieldDetail !== condition;
      detail.disabled = off;
      detail.hidden = off;
    }
    const apply = form.querySelector("[data-field-apply]");
    if (apply) apply.disabled = !ready(condition, state(form));
  }

  // Show one step of the panel ("" for the filters themselves).
  function show(step) {
    const root = panel();
    if (!root) return;
    const target = step ? root.querySelector(`[data-field-step="${step}"]`) : null;
    for (const child of root.children) {
      child.hidden = target ? child !== target : child.classList.contains("field-step");
    }
    if (target?.matches("form")) sync(target);
    const focus = target
      ? target.querySelector('input[type="radio"]:checked, [data-field-pick]')
      : null;
    focus?.focus();
  }

  // Back from a field's form: to the field list when the field has no
  // filter yet (it was picked there), else to the filters; focus goes to
  // the button that opened the step.
  function back(step) {
    const root = panel();
    const picked = step !== "pick" && root?.querySelector(`[data-field-pick="${step}"]`);
    show(picked ? "pick" : "");
    const opener =
      step === "pick"
        ? '[data-field-open="pick"]'
        : picked
          ? `[data-field-pick="${step}"]`
          : `[data-field-open="${step}"]`;
    root?.querySelector(opener)?.focus();
  }

  document.addEventListener("click", (event) => {
    const open = event.target.closest?.("[data-field-open]");
    if (open) {
      event.preventDefault();
      show(open.dataset.fieldOpen);
      return;
    }
    const step = event.target.closest?.("[data-field-back]")?.closest("[data-field-step]");
    if (step) {
      event.preventDefault();
      back(step.dataset.fieldStep);
    }
  });

  for (const type of ["change", "input"]) {
    document.addEventListener(type, (event) => {
      const form = event.target.closest?.("[data-field-form]");
      if (form) sync(form);
    });
  }

  // Closing the menu starts it again on the filters.
  document.addEventListener(
    "toggle",
    (event) => {
      if (event.target.id === "board-filter" && !event.target.open) show("");
    },
    true,
  );

  document.body.addEventListener("htmx:configRequest", (event) => {
    const form = event.detail.elt;
    if (!form?.matches?.("[data-field-form]")) return;
    const condition = chosen(form);
    if (dropsRadio(condition)) delete event.detail.parameters[`f.${form.dataset.fieldForm}`];
  });

  return { ready, dropsRadio };
});
