// "+ Add field filter" (K276.2): when Apply is enabled and which conditions
// leave the radio out of the query. The steps are proved in a browser.
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const filter = require("./field_filter.js");

const empty = { checked: 0, text: "", min: "", max: "" };

describe("field filter Apply", () => {
  it("is ready at once for has a value and is empty", () => {
    assert.equal(filter.ready("set", empty), true);
    assert.equal(filter.ready("empty", empty), true);
  });

  it("needs an option ticked for is any of", () => {
    assert.equal(filter.ready("in", empty), false);
    assert.equal(filter.ready("in", { ...empty, checked: 1 }), true);
  });

  it("needs text for contains, spaces are not text", () => {
    assert.equal(filter.ready("has", { ...empty, text: "  " }), false);
    assert.equal(filter.ready("has", { ...empty, text: "deploy" }), true);
  });

  it("needs one side for between", () => {
    assert.equal(filter.ready("range", empty), false);
    assert.equal(filter.ready("range", { ...empty, max: "2026-11-30" }), true);
    assert.equal(filter.ready("range", { ...empty, min: "3" }), true);
  });

  it("is never ready without a condition", () => {
    assert.equal(filter.ready("", { checked: 2, text: "x", min: "1", max: "2" }), false);
  });
});

describe("field filter query", () => {
  it("drops the radio when the inputs carry the condition", () => {
    assert.deepEqual(
      ["in", "has", "range", "set", "empty"].map(filter.dropsRadio),
      [true, true, true, false, false],
    );
  });
});
