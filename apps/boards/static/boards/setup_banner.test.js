// The setup banner's rules (K320). The DOM wiring is proved in a browser
// (K320.4's e2e); these are the dismissal memory, when the banner hides
// and when it crossfades.
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const banner = require("./setup_banner.js");

function memoryStorage(initial = {}) {
  const data = { ...initial };
  return {
    data,
    getItem: (key) => (key in data ? data[key] : null),
    setItem: (key, value) => {
      data[key] = String(value);
    },
  };
}

const throwing = {
  getItem() {
    throw new Error("blocked");
  },
  setItem() {
    throw new Error("blocked");
  },
};

describe("dismissal memory", () => {
  it("is kept per workspace in the tab's session", () => {
    const storage = memoryStorage();
    banner.remember(storage, "9");
    assert.deepEqual(storage.data, { "symban:setup-banner:9": "1" });
    assert.equal(banner.isDismissed(storage, "9"), true);
    assert.equal(banner.isDismissed(storage, "10"), false);
  });

  it("without storage the banner shows and a dismissal is not kept", () => {
    const warn = console.warn;
    console.warn = () => {};
    try {
      banner.remember(throwing, "9");
      assert.equal(banner.isDismissed(throwing, "9"), false);
      assert.equal(banner.isDismissed(null, "9"), false);
    } finally {
      console.warn = warn;
    }
  });
});

describe("shouldHide", () => {
  it("hides a dismissed call to finish setting up", () => {
    assert.equal(banner.shouldHide("connect", true), true);
    assert.equal(banner.shouldHide("talk", true), true);
    assert.equal(banner.shouldHide("talk", false), false);
  });

  it("always shows the done note: it is news, not the dismissed call", () => {
    assert.equal(banner.shouldHide("done", true), false);
  });
});

describe("transition", () => {
  it("crossfades a visible call into the done note", () => {
    assert.equal(banner.transition({ stage: "talk", visible: true }, "done", false), "crossfade");
  });

  it("switches at once under reduced motion", () => {
    assert.equal(banner.transition({ stage: "connect", visible: true }, "done", true), "instant");
  });

  it("does not animate what was not on screen, nor a call that stays a call", () => {
    assert.equal(banner.transition({ stage: "talk", visible: false }, "done", false), "instant");
    assert.equal(banner.transition({ stage: "talk", visible: true }, "talk", false), "none");
    assert.equal(banner.transition(null, "done", false), "instant");
  });

  it("crossfades in 150 ms, ease-out", () => {
    assert.deepEqual(banner.DUR, { swap: 150 });
    assert.equal(banner.EASE, "ease-out");
  });
});
