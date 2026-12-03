// The rules of the board's live status (K354), apart from the page so a
// `node --test` can hold them (K367, live_status.test.js): when "Live
// updates paused" is due and what #live-status says. tasks/live.js feeds
// them the socket's events and the poll's state, keeps the timers and draws
// the words.
//
// The pause: the socket down for 15 s in a row. Counted from the first
// close, so a reconnect that closes again keeps the count; an open stops it
// (a reconnect within 15 s shows nothing); only a message ends a pause
// already shown, as only a message proves the socket works. Never for the
// server's 5-minute close (4000) nor a hidden tab. The poll failing takes
// the place of "paused" until it answers again.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.LiveStatus = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const SLOW_AFTER_MS = 15000;
  const OFFLINE_AFTER_MS = 30000;
  const CLOSE_EXPIRED = 4000;

  // `downSince`: the first close of this drop; `dueAt`: when "paused" is
  // due, null while not counting; `slow`: "paused" is due.
  const IDLE = Object.freeze({ downSince: null, dueAt: null, slow: false });

  function closed(state, code, visible, now) {
    if (code === CLOSE_EXPIRED || !visible) return state;
    const downSince = state.downSince ?? now;
    return { ...state, downSince, dueAt: downSince + SLOW_AFTER_MS };
  }

  function opened(state) {
    return { ...state, dueAt: null };
  }

  // The page's timer for `dueAt` fired. It does not compare clocks: a
  // browser may fire a timer a millisecond early.
  function due(state) {
    if (state.dueAt === null) return state;
    return { ...state, dueAt: null, slow: true };
  }

  // `failingSince`: when the poll started failing, null while it answers.
  function notice(slow, failingSince, now) {
    if (failingSince !== null) {
      return now - failingSince >= OFFLINE_AFTER_MS ? "offline" : "reconnecting";
    }
    return slow ? "paused" : "none";
  }

  return { IDLE, closed, opened, due, notice };
});
