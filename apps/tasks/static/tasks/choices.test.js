// The send button's label for approval options (K269.2). The DOM wiring
// (change events, disabling) is proved in a browser. K381: the choices a
// person changed and has not sent, which the live update must not undo.
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const choices = require("./choices.js");

describe("choices", () => {
  it("names the one option a single choice sends", () => {
    assert.equal(choices.sendLabel(["B"], false), "Send B");
  });

  it("counts the options several choices send", () => {
    assert.equal(choices.sendLabel(["A"], true), "Send 1 choice");
    assert.equal(choices.sendLabel(["A", "C"], true), "Send 2 choices");
  });

  it("names nothing when nothing is checked", () => {
    assert.equal(choices.sendLabel([], true), "Send");
    assert.equal(choices.sendLabel([], false), "Send");
  });
});

// The inputs of a wait box as the browser has them: `defaultChecked` is the
// server's `checked` attribute, `checked` what the person left.
function box(...inputs) {
  return { querySelectorAll: () => inputs };
}

describe("changed (K381)", () => {
  it("is true when the person checked another option", () => {
    const a = { checked: true, defaultChecked: true };
    const c = { checked: true, defaultChecked: false };
    assert.equal(choices.changed(box(a, c)), true);
  });

  it("is true when the person unchecked the recommended option", () => {
    const a = { checked: false, defaultChecked: true };
    assert.equal(choices.changed(box(a, { checked: false, defaultChecked: false })), true);
  });

  it("is false while the choices are as the server sent them", () => {
    const a = { checked: true, defaultChecked: true };
    assert.equal(choices.changed(box(a, { checked: false, defaultChecked: false })), false);
  });

  it("is false without options", () => {
    assert.equal(choices.changed(box()), false);
  });
});
