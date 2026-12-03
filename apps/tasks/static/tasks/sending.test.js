// The sending state's rules (K164, option A). The DOM wiring is proved in a
// browser; these are the timings, the swap hold and the words.
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const sending = require("./sending.js");

describe("sending state", () => {
  it("uses the approved timings", () => {
    assert.deepEqual(sending.DUR, {
      delay: 150,
      minVisible: 300,
      slow: 4000,
      timeout: 10000,
      label: 120,
      grow: 260,
      count: 220,
      exit: 300,
      bubble: 220,
    });
  });

  it("holds a swap until the spinner has shown for 300 ms, and only then", () => {
    assert.equal(sending.swapDelay(null, 500), 0);
    assert.equal(sending.swapDelay(1000, 1100), 200);
    assert.equal(sending.swapDelay(1000, 1400), 0);
  });

  it("keeps the element's own swap and adds the hold", () => {
    assert.equal(sending.delayedSwap("outerHTML", 200), "outerHTML swap:200ms");
    assert.equal(sending.delayedSwap(null, 120), "innerHTML swap:120ms");
    assert.equal(sending.delayedSwap("outerHTML swap:1s", 0), "outerHTML");
  });

  it("tells a timeout, being offline and a server failure apart", () => {
    assert.equal(sending.reasonOf("htmx:timeout", {}), "timeout");
    assert.equal(sending.reasonOf("htmx:sendError", {}), "offline");
    assert.equal(sending.reasonOf("htmx:responseError", { xhr: { status: 503 } }), "server");
  });

  it("does not promise kept text when the form has no field (a card's Approve)", () => {
    assert.equal(
      sending.failureText("Approving…", "offline", false),
      "Couldn't approve. You seem to be offline.",
    );
  });

  it("says what failed and that the text is kept", () => {
    assert.equal(
      sending.failureText("Posting…", "timeout"),
      "Couldn't post the comment. The server took too long. Your text is kept.",
    );
    assert.equal(
      sending.failureText("Adding…", "offline"),
      "Couldn't add the task. You seem to be offline. Your text is kept.",
    );
    assert.equal(
      sending.failureText("Approving…", "server"),
      "Couldn't approve. Something went wrong on our side. Your text is kept.",
    );
  });
});

describe("retry", () => {
  function fakeForm() {
    const calls = [];
    const form = {
      requestSubmit: (...args) => calls.push(args),
      contains: (el) => el.form === form,
    };
    return { form, calls };
  }

  it("resends with the button that sent it, so a retry after a 500 keeps its action", () => {
    // Review of #255: Approve / Reply carry name="action" on the button; a
    // retry without it was a 400 "Choose approve or reply."
    const { form, calls } = fakeForm();
    const clicked = [];
    const approve = { form, isConnected: true, name: "action", value: "approve" };
    approve.click = () => clicked.push(approve.value);
    sending.resubmit(form, approve);
    assert.deepEqual([clicked, calls], [["approve"], []]);
  });

  it("sends the form alone when it had no button or the button is gone", () => {
    const { form, calls } = fakeForm();
    sending.resubmit(form, null);
    sending.resubmit(form, { form, isConnected: false });
    sending.resubmit(form, { form: {}, isConnected: true });
    assert.deepEqual(calls, [[], [], []]);
  });
});
