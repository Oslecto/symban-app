// The walk-through's rules (K337). The DOM wiring is proved in a browser
// (core/test_e2e_software_factory.py).
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const { clampStep, tabAfter, cardState, stepLabel } = require("./software_factory.js");

describe("clampStep", () => {
  it("keeps a step inside the story", () => {
    assert.equal(clampStep(3, 8), 3);
    assert.equal(clampStep(-1, 8), 0);
    assert.equal(clampStep(8, 8), 7);
  });
});

describe("stepLabel", () => {
  it("counts from one", () => {
    assert.equal(stepLabel(0, 8), "Step 1 of 8");
    assert.equal(stepLabel(6, 7), "Step 7 of 7");
  });
});

describe("tabAfter", () => {
  it("moves with the arrows and wraps around", () => {
    assert.equal(tabAfter(0, "ArrowRight", 2), 1);
    assert.equal(tabAfter(1, "ArrowRight", 2), 0);
    assert.equal(tabAfter(0, "ArrowLeft", 2), 1);
  });

  it("jumps with Home and End", () => {
    assert.equal(tabAfter(1, "Home", 3), 0);
    assert.equal(tabAfter(0, "End", 3), 2);
  });

  it("ignores any other key", () => {
    assert.equal(tabAfter(0, "Enter", 2), null);
  });
});

describe("cardState", () => {
  const ask = { status: "waiting", ask: "Where does it live? A or B." };

  it("waits on you until you approve", () => {
    assert.deepEqual(cardState(ask, false), {
      status: "waiting",
      ask: "Where does it live? A or B.",
      approved: false,
    });
  });

  it("goes back to working once approved", () => {
    assert.deepEqual(cardState(ask, true), { status: "working", ask: "", approved: true });
  });

  it("leaves a step without a question as it is", () => {
    assert.deepEqual(cardState({ status: "stopped" }, true), {
      status: "stopped",
      ask: "",
      approved: false,
    });
  });
});
