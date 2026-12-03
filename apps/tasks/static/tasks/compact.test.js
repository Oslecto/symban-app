// The compact open card's rules (K163, approved A rev 2). The DOM wiring is
// proved in a browser; these are the numbers and words it uses.
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const compact = require("./compact.js");

describe("compact open card", () => {
  it("shows the latest 5 entries on open, all of them when there are fewer", () => {
    assert.equal(compact.keepShown(0, 0, 23), 5);
    assert.equal(compact.keepShown(0, 0, 3), 3);
  });

  it("keeps what was revealed through a live swap and shows new entries below it", () => {
    assert.equal(compact.keepShown(10, 23, 23), 10);
    assert.equal(compact.keepShown(10, 23, 25), 12);
    assert.equal(compact.keepShown(5, 23, 24), 6);
    assert.equal(compact.keepShown(12, 12, 9), 9);
  });

  it("shows down to the entry a Mentions link points at (K115.5)", () => {
    assert.equal(compact.withTarget(5, 23, 2), 21);
    assert.equal(compact.withTarget(5, 23, 20), 5);
    assert.equal(compact.withTarget(5, 23, -1), 5);
  });

  it("labels the next batch of 5 and how many stay hidden", () => {
    assert.deepEqual(compact.earlierLabel(18), {
      text: "Show 5 earlier",
      count: " · 18 hidden",
      spoken: ", 18 hidden",
    });
    assert.deepEqual(compact.earlierLabel(3), { text: "Show 3 earlier", count: "", spoken: "" });
  });

  it("announces the reveal and what is left", () => {
    assert.equal(compact.revealAnnouncement(5, 13), "Showing 5 earlier updates. 13 still hidden.");
    assert.equal(compact.revealAnnouncement(3, 0), "Showing 3 earlier updates. All updates shown.");
    assert.equal(compact.revealAnnouncement(1, 0), "Showing 1 earlier update. All updates shown.");
  });

  it("staggers a batch by 30 ms with the oldest landing last, under 350 ms in all", () => {
    assert.deepEqual(compact.staggerDelays(5), [120, 90, 60, 30, 0]);
    assert.ok(compact.staggerDelays(5)[0] + compact.DUR.grow < 350);
  });

  it("clamps only a description longer than 5 lines", () => {
    assert.equal(compact.needsClamp(5 * 19.5, 19.5), false);
    assert.equal(compact.needsClamp(6 * 19.5, 19.5), true);
  });

  it("makes the closed control the fade band itself, and Show less below the open text (K368)", () => {
    assert.deepEqual(compact.descControl(false), { label: "Show more", expanded: "false", band: true });
    assert.deepEqual(compact.descControl(true), { label: "Show less", expanded: "true", band: false });
  });

  it("uses the approved timings and easing", () => {
    assert.deepEqual(compact.DUR, { open: 220, close: 180, grow: 220, fade: 180, stagger: 30 });
    assert.equal(compact.EASE.enter, "cubic-bezier(.2,.8,.2,1)");
    assert.equal(compact.EASE.exit, "cubic-bezier(.4,0,1,1)");
  });
});
