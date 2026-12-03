// The text quote.js quotes from the file's selection (K386). Firefox answers
// "" for Selection.toString() once the comment box has had focus, though the
// range still holds the text: so the second quote, after the first focused
// the box, never showed its button. Fakes stand in for the Selection and the
// Range; the wiring is proved in a browser (test_e2e_quote.py).
const { afterEach, describe, it } = require("node:test");
const assert = require("node:assert/strict");
const Quote = require("./quote.js");

const text = (value) => ({ toString: () => value });

describe("selected text", () => {
  it("takes the selection's own text, line breaks and all", () => {
    const selection = text("Ship the export first.\n\nCap at 5000 rows.");
    const range = text("Ship the export first.Cap at 5000 rows.");
    assert.equal(Quote.selectedText(selection, range), "Ship the export first.\n\nCap at 5000 rows.");
  });

  it("falls back to the range when the selection reads empty (Firefox)", () => {
    assert.equal(Quote.selectedText(text(""), text("Cap at 5000 rows.")), "Cap at 5000 rows.");
  });

  it("is empty when nothing is selected", () => {
    assert.equal(Quote.selectedText(text(""), text("")), "");
  });
});

// The pane before quote.js has set it up (K393): beside.js focuses the
// file's title, then announces `beside:shown`. On the first file the focus
// reached quote.js while the pane had none of its buttons yet, and offering
// a diagram threw. Fakes stand in for the page: quote.js only wires itself
// where there is a `document`.
describe("a pane quote.js has not set up yet", () => {
  const saved = { document: globalThis.document, window: globalThis.window };
  afterEach(() => Object.assign(globalThis, saved));

  // The listeners read the page when they run: the fakes stay until the
  // test ends.
  function load(pane) {
    const listeners = {};
    const on = (type, handler) => (listeners[type] = handler);
    globalThis.window = { matchMedia: () => ({ matches: true }) };
    globalThis.document = {
      addEventListener: on,
      body: { addEventListener: on },
      querySelector: (selector) => (selector === "#task-modal[open] [data-beside]" ? pane : null),
    };
    const path = require.resolve("./quote.js");
    delete require.cache[path];
    require(path);
    delete require.cache[path];
    return listeners;
  }

  function fakePane(parts) {
    return { hidden: false, contains: () => true, querySelector: (selector) => parts[selector] ?? null };
  }

  const title = { closest: () => null };

  it("takes focus on the file's title without an error", () => {
    const listeners = load(fakePane({}));
    assert.doesNotThrow(() => listeners.focusin({ target: title }));
  });

  it("still hides the diagram button once set up", () => {
    const diagram = { hidden: false };
    const listeners = load(fakePane({ "[data-quote-live]": {}, "[data-quote-diagram]": diagram }));
    listeners.focusin({ target: title });
    assert.equal(diagram.hidden, true);
  });
});

// K392: every source of the card quotes the same way, under its own origin
// line (rendered by the server, or the file's name).
describe("a quote", () => {
  it("goes under its origin, every line behind '> '", () => {
    assert.equal(
      Quote.quoted("In [Ana Lima's comment](/t/7/#entry-9):", "Ship it.\n\nToday.\n"),
      "In [Ana Lima's comment](/t/7/#entry-9):\n> Ship it.\n>\n> Today.",
    );
  });

  it("of a file names it in code, a backtick in the name too", () => {
    assert.equal(Quote.fileOrigin("plan.md"), "In `plan.md`:");
    assert.equal(Quote.fileOrigin("a`b.md"), "In `` a`b.md ``:");
  });
});

describe("the quotes in a comment", () => {
  it("count one per origin line of any source", () => {
    const comment = [
      "In `plan.md`:\n> Ship.",
      "In the description:\n> Cap at 5000 rows.",
      "In [Ana Lima's comment](/t/7/#entry-9):\n> Why?",
      "In [Dev's request](/t/7/#entry-12):\n> Two options.",
      "Agreed.",
    ].join("\n\n");
    assert.equal(Quote.countQuotes(comment), 4);
  });

  it("leave out what only looks like one", () => {
    assert.equal(Quote.countQuotes("In the end:\nIn [a link](x) we said:\n> In the description:"), 0);
  });
});

// Fake nodes: an element answers closest(); a text node goes through its
// parent, as in the DOM.
describe("the source of a selection", () => {
  const element = (source) => ({ nodeType: 1, closest: () => source });
  const textIn = (parent) => ({ nodeType: 3, parentElement: parent });
  const comment = { id: "entry-9" };
  const answer = { id: "entry-12" };

  it("is the one source both ends lie in", () => {
    assert.equal(Quote.sharedSource(textIn(element(comment)), element(comment)), comment);
  });

  it("is none across two sources", () => {
    assert.equal(Quote.sharedSource(textIn(element(comment)), textIn(element(answer))), null);
  });

  it("is none when an end is outside every source", () => {
    assert.equal(Quote.sharedSource(element(null), textIn(element(comment))), null);
    assert.equal(Quote.sharedSource(element(comment), element(null)), null);
  });
});

describe("the keyboard pick", () => {
  it("starts on the first block, whichever arrow", () => {
    assert.deepEqual(Quote.pick(null, 1, false, 4, false), { anchor: 0, focus: 0 });
    assert.deepEqual(Quote.pick(null, -1, false, 4, false), { anchor: 0, focus: 0 });
  });

  it("starts on the newest entry going up the activity", () => {
    assert.deepEqual(Quote.pick(null, -1, false, 4, true), { anchor: 3, focus: 3 });
    assert.deepEqual(Quote.pick(null, 1, false, 4, true), { anchor: 0, focus: 0 });
  });

  it("extends a range of blocks with Shift, never of entries", () => {
    assert.deepEqual(Quote.pick({ anchor: 1, focus: 1 }, 1, true, 4, false), { anchor: 1, focus: 2 });
    assert.deepEqual(Quote.pick({ anchor: 1, focus: 1 }, 1, true, 4, true), { anchor: 2, focus: 2 });
  });

  it("stays within the items and picks nothing among none", () => {
    assert.deepEqual(Quote.pick({ anchor: 3, focus: 3 }, 1, false, 4, false), { anchor: 3, focus: 3 });
    assert.deepEqual(Quote.pick({ anchor: 0, focus: 0 }, -1, false, 4, true), { anchor: 0, focus: 0 });
    assert.equal(Quote.pick(null, 1, false, 0, true), null);
  });
});

// K392.2 (the owner on request 435): a quote of the Waiting on you question
// goes into that request's reply note; every other source, into the
// comment. The source names its box in `data-quote-target`.
describe("where a quote lands", () => {
  it("is the comment box by default", () => {
    assert.deepEqual(Quote.landing({}), { box: "#comment-form textarea", words: "Quoted in your comment" });
  });

  it("is the box a source names, a reply note", () => {
    assert.deepEqual(Quote.landing({ quoteTarget: "#answer-text" }), {
      box: "#answer-text",
      words: "Quoted in your reply",
    });
  });
});
