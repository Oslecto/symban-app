// The who-tip's rules (K219.4, approval #207 option 6A): timings, the lines
// it lists and where the balloon goes. The DOM wiring (mouse, keyboard and
// touch) is proved in a browser.
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const whoTip = require("./who_tip.js");

describe("who-tip", () => {
  it("uses the approved timings", () => {
    assert.deepEqual(whoTip.DUR, { hover: 300, focus: 600, leave: 80 });
  });

  it("reads one entry per assignee, the +N bubble holding several", () => {
    assert.deepEqual(
      whoTip.entriesOf([["Design · Working"], ["Ana Lima", ""], ["Dev · Error\nOps"]]),
      [
        { line: "Design · Working", via: "" },
        { line: "Ana Lima", via: "" },
        { line: "Dev · Error", via: "" },
        { line: "Ops", via: "" },
      ],
    );
    assert.deepEqual(whoTip.entriesOf([[""], [null], [undefined]]), []);
  });

  it("pairs each line with its via line (K240.2)", () => {
    assert.deepEqual(
      whoTip.entriesOf([
        ["Dev · Working", "via Rita Moraes"],
        ["Product · Working\nOps\nReview · Error", "via token Claude desktop\n\nvia Ana Souza"],
      ]),
      [
        { line: "Dev · Working", via: "via Rita Moraes" },
        { line: "Product · Working", via: "via token Claude desktop" },
        { line: "Ops", via: "" },
        { line: "Review · Error", via: "via Ana Souza" },
      ],
    );
  });

  it("centres the balloon 8px above its anchor", () => {
    const anchor = { left: 100, top: 200, width: 40, bottom: 220 };

    assert.deepEqual(whoTip.place(anchor, { width: 80, height: 30 }, 1280), { left: 80, top: 162 });
  });

  it("keeps 12px from either edge of a 360px screen", () => {
    const tip = { width: 200, height: 30 };

    assert.equal(whoTip.place({ left: 0, top: 200, width: 20, bottom: 220 }, tip, 360).left, 12);
    assert.equal(whoTip.place({ left: 340, top: 200, width: 20, bottom: 220 }, tip, 360).left, 148);
  });

  it("goes below the anchor when there is no room above", () => {
    const anchor = { left: 100, top: 20, width: 40, bottom: 40 };

    assert.equal(whoTip.place(anchor, { width: 80, height: 30 }, 1280).top, 48);
  });
});
