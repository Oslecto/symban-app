// The task modal's close bar (K296). A fake IntersectionObserver stands in
// for the browser: the assertions are about what the watcher asks it for
// and the flag it sets on the dialog. The layout is proved in a browser.
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const ModalBar = require("./modal_bar.js");

class FakeObserver {
  static last = null;

  constructor(callback, options) {
    this.callback = callback;
    this.options = options;
    this.watched = [];
    this.disconnected = false;
    FakeObserver.last = this;
  }

  observe(element) {
    this.watched.push(element);
  }

  disconnect() {
    this.disconnected = true;
  }

  report(isIntersecting) {
    this.callback([{ isIntersecting }]);
  }
}

function fakeDialog({ bar = { offsetHeight: 52 }, head = { name: "head" } } = {}) {
  const attributes = new Set();
  const parts = { "[data-modal-head]": head, ".task-modal-bar": bar };
  return {
    attributes,
    querySelector: (selector) => parts[selector] ?? null,
    toggleAttribute(name, on) {
      if (on) attributes.add(name);
      else attributes.delete(name);
    },
  };
}

describe("close bar", () => {
  it("watches the head inside the dialog, below the bar's height", () => {
    const dialog = fakeDialog({ bar: { offsetHeight: 56 } });

    ModalBar.watch(dialog, FakeObserver);

    const observer = FakeObserver.last;
    assert.equal(observer.options.root, dialog);
    assert.equal(observer.options.rootMargin, "-56px 0px 0px 0px");
    assert.deepEqual(observer.watched, [dialog.querySelector("[data-modal-head]")]);
  });

  it("marks the dialog stuck when the head scrolls under the bar, and back", () => {
    const dialog = fakeDialog();
    ModalBar.watch(dialog, FakeObserver);

    FakeObserver.last.report(false);
    assert.deepEqual([...dialog.attributes], ["data-stuck"]);

    FakeObserver.last.report(true);
    assert.deepEqual([...dialog.attributes], []);
  });

  it("stops watching when asked", () => {
    const dialog = fakeDialog();

    const stop = ModalBar.watch(dialog, FakeObserver);
    stop();

    assert.equal(FakeObserver.last.disconnected, true);
  });

  it("does nothing without a head, a bar or IntersectionObserver", () => {
    FakeObserver.last = null;

    ModalBar.watch(fakeDialog({ head: null }), FakeObserver)();
    ModalBar.watch(fakeDialog({ bar: null }), FakeObserver)();
    ModalBar.watch(fakeDialog(), undefined)();

    assert.equal(FakeObserver.last, null);
  });
});
