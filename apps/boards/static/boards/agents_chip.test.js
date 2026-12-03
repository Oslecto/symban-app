// The agents chip's rules (K180; always on screen since K336). The full DOM wiring is proved in a
// browser; these are the timings, the Dismiss memory, when it moves and
// the one-time open, on a small fake page.
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const chip = require("./agents_chip.js");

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

// A fake element: enough of the DOM for agents_chip.js.
function element(id, dataset = {}) {
  const el = {
    id,
    dataset: { ...dataset },
    hidden: false,
    attributes: {},
    children: [],
    animations: [],
    focused: 0,
    isConnected: true,
    setAttribute(name, value) {
      this.attributes[name] = value;
    },
    removeAttribute(name) {
      delete this.attributes[name];
      if (name === "id") this.id = "";
    },
    contains(other) {
      return other === this || this.children.some((child) => child.contains(other));
    },
    querySelector() {
      return null;
    },
    animate(keyframes, options) {
      const anim = { keyframes, options, finished: Promise.resolve() };
      this.animations.push(anim);
      return anim;
    },
    focus() {
      this.focused += 1;
    },
    cloneNode() {
      return element(this.id, this.dataset);
    },
    append(node) {
      this.children.push(node);
    },
    remove() {
      this.isConnected = false;
    },
    style: {},
  };
  return el;
}

// Colours as getComputedStyle reads them: amber unless the chip is neutral
// (active, or dismissed), as app.css paints it.
function computedStyle(box) {
  return (el) => {
    if (el.id !== "agents-chip-button") return {};
    const neutral = box.dataset.state === "active" || "dismissed" in box.dataset;
    return neutral
      ? { backgroundColor: "white", borderColor: "gray", color: "slate" }
      : { backgroundColor: "cream", borderColor: "sand", color: "amber" };
  };
}

function page({ dataset, storage = memoryStorage(), reduced = false } = {}) {
  const box = element("agents-chip", { board: "4", state: "idle", dismissKey: "idle:T1", ...dataset });
  const button = element("agents-chip-button");
  const pop = element("agents-pop");
  pop.hidden = true;
  box.children.push(button, pop);
  const byId = { "agents-chip": box, "agents-chip-button": button, "agents-pop": pop };
  const doc = {
    activeElement: null,
    getElementById: (id) => byId[id] || null,
    querySelector: () => null,
    defaultView: {
      localStorage: storage,
      matchMedia: () => ({ matches: reduced }),
      getComputedStyle: computedStyle(box),
    },
  };
  return { doc, box, button, pop, storage };
}

describe("agents chip", () => {
  it("uses the approved timings", () => {
    assert.deepEqual(chip.DUR, { swap: 150, tone: 220, pop: 180, autoOpen: 300 });
    assert.equal(chip.EASE.enter, "cubic-bezier(.2,.8,.2,1)");
    assert.equal(chip.EASE.swap, "ease-out");
  });

  it("keeps a Dismiss per board, for one episode", () => {
    const storage = memoryStorage();
    chip.remember(storage, 4, "idle:T1");

    assert.equal(chip.isDismissed(storage, 4, "idle:T1"), true);
    assert.equal(chip.isDismissed(storage, 4, "idle:T2"), false);
    assert.equal(chip.isDismissed(storage, 5, "idle:T1"), false);
    assert.equal(storage.data["symban:agents-chip:4"], "idle:T1");
  });

  it("shows the chip when storage is missing or throws", () => {
    const broken = {
      getItem() {
        throw new Error("blocked");
      },
      setItem() {
        throw new Error("blocked");
      },
    };
    const warn = console.warn;
    console.warn = () => {};
    try {
      assert.equal(chip.isDismissed(broken, 4, "idle:T1"), false);
      assert.doesNotThrow(() => chip.remember(broken, 4, "idle:T1"));
      assert.equal(chip.isDismissed(null, 4, "idle:T1"), false);
    } finally {
      console.warn = warn;
    }
  });

  it("tells what a swap did to the chip on screen", () => {
    const at = (state) => ({ state });
    assert.equal(chip.change(at("idle"), at("off")), "swap");
    assert.equal(chip.change(at("active"), at("idle")), "swap");
    assert.equal(chip.change(at("active"), at("active")), "none");
    assert.equal(chip.change(null, at("idle")), "none");
  });

  it("does not move with reduced motion or in a quiet swap", () => {
    assert.equal(chip.motionFor("swap", true, true), null);
    assert.equal(chip.motionFor("swap", false, false), null);
    assert.equal(chip.motionFor("swap", true, false).options.duration, 150);
    assert.equal(chip.motionFor("pop", true, false).options.duration, 180);
  });

  it("turns a dismissed chip neutral, keeps it, and colours it again with a new episode", () => {
    // K336, decision 2A in request 325: Dismiss no longer hides the chip.
    const { doc, box, storage } = page();
    chip.dismiss(doc);

    assert.equal(box.hidden, false);
    assert.equal("dismissed" in box.dataset, true);
    assert.equal(storage.data["symban:agents-chip:4"], "idle:T1");

    box.dataset.dismissKey = "idle:T2";
    chip.sync(doc);
    assert.equal(box.hidden, false);
    assert.equal("dismissed" in box.dataset, false);
  });

  it("never marks an active chip dismissed: it has no episode", () => {
    const storage = memoryStorage({ "symban:agents-chip:4": "idle:T1" });
    const { doc, box } = page({ dataset: { state: "active", dismissKey: undefined }, storage });
    delete box.dataset.dismissKey;

    chip.sync(doc);

    assert.equal("dismissed" in box.dataset, false);
  });

  it("gives focus back to the chip after Dismiss", () => {
    const { doc, button, pop } = page();
    pop.hidden = false;
    doc.activeElement = pop;
    pop.contains = () => true;

    chip.dismiss(doc);

    assert.equal(button.focused, 1);
  });

  it("dismisses at once, with no motion, and closes the popover", () => {
    const { doc, button, pop } = page();
    pop.hidden = false;

    chip.dismiss(doc);

    assert.equal(pop.hidden, true);
    assert.equal(button.attributes["aria-expanded"], "false");
    assert.equal(button.animations.length + pop.animations.length, 0);
  });

  it("opens a new board's popover once, after 300 ms, without moving focus", () => {
    const { doc, box, button, pop } = page({ dataset: { state: "off", autoOpen: "" } });
    const scheduled = [];
    const schedule = (fn, ms) => scheduled.push([fn, ms]);

    chip.autoOpen(doc, schedule);
    chip.autoOpen(doc, schedule);

    assert.equal(scheduled.length, 1);
    assert.equal(scheduled[0][1], 300);
    assert.equal(pop.hidden, true);
    scheduled[0][0]();
    assert.equal(pop.hidden, false);
    assert.equal(button.attributes["aria-expanded"], "true");
    assert.equal(button.focused, 0);
    assert.equal(pop.animations.length, 1);
    assert.equal("autoOpen" in box.dataset, false);
  });

  it("opens a new board's popover without motion when motion is reduced", () => {
    const { doc, pop } = page({ dataset: { autoOpen: "" }, reduced: true });
    let run = null;

    chip.autoOpen(doc, (fn) => {
      run = fn;
    });
    run();

    assert.equal(pop.hidden, false);
    assert.equal(pop.animations.length, 0);
  });

  it("does not open a dismissed chip by itself", () => {
    const storage = memoryStorage({ "symban:agents-chip:4": "idle:T0" });
    const { doc, box } = page({ dataset: { state: "off", dismissKey: "idle:T0", autoOpen: "" }, storage });
    chip.sync(doc);
    const scheduled = [];

    chip.autoOpen(doc, (fn, ms) => scheduled.push([fn, ms]));

    assert.equal("dismissed" in box.dataset, true);
    assert.equal(scheduled.length, 0);
  });

  it("does not open a chip the setup banner hides (K320)", () => {
    // CSS hides the "Agents off" chip while the banner asks to connect the
    // AI: opened unseen, the popover would show up when the banner is
    // dismissed.
    const { doc, box, pop } = page({ dataset: { state: "off", autoOpen: "" } });
    box.checkVisibility = () => false;
    let run = null;

    chip.autoOpen(doc, (fn) => {
      run = fn;
    });
    run?.();

    assert.equal(pop.hidden, true);
  });

  it("moves its colours from the old state's in 220 ms after someone else's change, not when quiet", () => {
    const neutral = { backgroundColor: "white", borderColor: "gray", color: "slate" };
    const before = { state: "active", open: false, focusId: "", colors: neutral };
    const live = page();
    chip.afterSwap(live.doc, before, true);
    const tone = live.button.animations.find((anim) => anim.options.duration === 220);
    assert.deepEqual(tone.keyframes, [neutral, { backgroundColor: "cream", borderColor: "sand", color: "amber" }]);
    assert.equal(tone.options.easing, "ease-out");

    const quiet = page();
    chip.afterSwap(quiet.doc, before, false);
    assert.equal(quiet.button.animations.length, 0);

    const reduced = page({ reduced: true });
    chip.afterSwap(reduced.doc, before, true);
    assert.equal(reduced.button.animations.length, 0);
  });

  it("keeps its colours still when they did not change", () => {
    const amber = { backgroundColor: "cream", borderColor: "sand", color: "amber" };
    const { doc, button } = page();

    chip.afterSwap(doc, { state: "idle", open: false, focusId: "", colors: amber }, true);

    assert.equal(button.animations.filter((anim) => anim.options.duration === 220).length, 0);
  });

  it("reads the chip's colours before a swap", () => {
    const { doc } = page({ dataset: { state: "active" } });

    assert.deepEqual(chip.read(doc).colors, { backgroundColor: "white", borderColor: "gray", color: "slate" });
  });

  it("keeps the popover open and the focus on the chip across a swap", () => {
    const { doc, button, pop } = page();
    const before = { state: "idle", open: true, focusId: "agents-chip-button", colors: null };

    chip.afterSwap(doc, before, true);

    assert.equal(pop.hidden, false);
    assert.equal(pop.animations.length, 0);
    assert.equal(button.focused, 1);
  });
});
