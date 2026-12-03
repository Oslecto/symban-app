// The keys of the comment box floating over the expanded .md (K390, option C
// as the owner adjusted it on request 429): it opens open; Esc inside it
// minimizes it to "Comment", and C, away from any field, opens it again.
// The wiring (focus, the draft kept, the end of the file's scroll) is
// beside.js's own, seen in the browser.
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const Beside = require("./beside.js");

const open = { expanded: true, minimized: false, inComposer: false, typing: false, modified: false };
const minimized = { ...open, minimized: true };

describe("the floating comment box's keys", () => {
  it("minimizes on Esc from inside the open box", () => {
    assert.equal(Beside.composerKey("Escape", { ...open, inComposer: true, typing: true }), "minimize");
  });

  it("leaves Esc outside the box to close the file", () => {
    assert.equal(Beside.composerKey("Escape", open), null);
  });

  it("leaves Esc alone once minimized", () => {
    assert.equal(Beside.composerKey("Escape", { ...minimized, inComposer: true }), null);
  });

  it("opens the minimized box on C, either case", () => {
    assert.equal(Beside.composerKey("c", minimized), "open");
    assert.equal(Beside.composerKey("C", minimized), "open");
  });

  it("never takes C from a field being typed in", () => {
    assert.equal(Beside.composerKey("c", { ...minimized, typing: true }), null);
  });

  it("never takes C with a modifier (copy stays copy)", () => {
    assert.equal(Beside.composerKey("c", { ...minimized, modified: true }), null);
  });

  it("ignores C while the box is open", () => {
    assert.equal(Beside.composerKey("c", open), null);
  });

  it("does nothing beside the card, not expanded", () => {
    assert.equal(Beside.composerKey("Escape", { ...open, expanded: false, inComposer: true }), null);
    assert.equal(Beside.composerKey("c", { ...minimized, expanded: false }), null);
  });
});
