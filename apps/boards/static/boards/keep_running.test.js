// The "Keep it running" modal's rules (K196): where Tab goes at the edges
// and what counts as a click on the backdrop. The DOM wiring is proved in a
// browser (Playwright).
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const { nextFocus, onBackdrop } = require("./keep_running.js");

describe("nextFocus", () => {
  const dialog = { name: "dialog" };
  const [close, link, copy] = [{ name: "close" }, { name: "link" }, { name: "copy" }];
  const items = [close, link, copy];

  it("wraps Tab from the last control to the first", () => {
    assert.equal(nextFocus(items, copy, false, dialog), close);
  });

  it("wraps Shift+Tab from the first control to the last", () => {
    assert.equal(nextFocus(items, close, true, dialog), copy);
  });

  it("sends Shift+Tab from the dialog itself to the last control", () => {
    assert.equal(nextFocus(items, dialog, true, dialog), copy);
  });

  it("leaves a move between controls to the browser", () => {
    assert.equal(nextFocus(items, link, false, dialog), null);
    assert.equal(nextFocus(items, link, true, dialog), null);
  });

  it("does nothing without controls", () => {
    assert.equal(nextFocus([], dialog, false, dialog), null);
  });
});

describe("onBackdrop", () => {
  const dialog = { name: "dialog" };
  const box = { left: 100, right: 500, top: 50, bottom: 400 };

  it("is a click on the dialog outside its box", () => {
    assert.equal(onBackdrop(box, dialog, dialog, 20, 20), true);
  });

  it("is not a click on the dialog's own padding", () => {
    assert.equal(onBackdrop(box, dialog, dialog, 110, 60), false);
  });

  it("is not a click on a control inside", () => {
    assert.equal(onBackdrop(box, { name: "copy" }, dialog, 20, 20), false);
  });
});
