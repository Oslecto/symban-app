// The live status rules (K354), moved out of the browser by K367. The page
// wiring (the timers, the words, the ring, "resumed" said once) is proved
// in a browser by apps/boards/test_e2e_live_status.py.
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const live = require("./live_status.js");

const DROPPED = 1011;
const RECYCLED = 4000;

// The board's socket through a drop: each [ms, event] in order, as
// tasks/live.js reports them, then the timer of `dueAt` if one is set.
function run(events) {
  let state = live.IDLE;
  for (const [at, event, code] of events) {
    if (event === "close") state = live.closed(state, code, true, at);
    if (event === "open") state = live.opened(state);
  }
  return live.due(state);
}

describe("paused is due", () => {
  it("after 15 s of a drop, counted from its first close", () => {
    // Reconnects at 1, 3 and 8 s close again at once.
    const state = live.closed(live.closed(live.IDLE, DROPPED, true, 0), DROPPED, true, 8000);
    assert.equal(state.dueAt, 15000);
    assert.equal(live.due(state).slow, true);
  });
});

describe("a short drop shows nothing", () => {
  it("a reconnect that opens within 15 s stops the count", () => {
    const state = run([
      [0, "close", DROPPED],
      [1000, "close", DROPPED],
      [3000, "close", DROPPED],
      [8000, "open"],
    ]);
    assert.deepEqual(state, { downSince: 0, dueAt: null, slow: false });
  });
});

describe("the server's recycle shows nothing", () => {
  it("its 5-minute close (4000) starts no count", () => {
    const state = run([[0, "close", RECYCLED]]);
    assert.deepEqual(state, live.IDLE);
  });

  it("nor does a close in a hidden tab", () => {
    assert.deepEqual(live.closed(live.IDLE, DROPPED, false, 0), live.IDLE);
  });
});

describe("what the status says", () => {
  it("is paused while the poll answers", () => {
    assert.equal(live.notice(true, null, 50000), "paused");
    assert.equal(live.notice(false, null, 50000), "none");
  });

  it("is the poll's failure in the place of paused", () => {
    assert.equal(live.notice(true, 8000, 16000), "reconnecting");
    assert.equal(live.notice(true, 8000, 38000), "offline");
  });
});
