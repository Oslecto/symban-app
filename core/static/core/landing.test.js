// The loop's step order (K253). The DOM wiring is proved in a browser.
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const { nextStep } = require("./landing.js");

describe("nextStep", () => {
  it("goes to the following step", () => {
    assert.equal(nextStep(0, 4), 1);
    assert.equal(nextStep(2, 4), 3);
  });

  it("wraps from the last step to the first", () => {
    assert.equal(nextStep(3, 4), 0);
  });
});
