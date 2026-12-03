// The @ autocomplete's rules (K115.6): when the list opens, who it offers
// and what it inserts. The DOM wiring (ARIA, keyboard, the modal's Esc) is
// proved in a browser.
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const mentions = require("./mentions.js");

const ANA = { ref: "person:3", name: "Ana Lima", kind: "person", color: "" };
const BRUNO = { ref: "person:4", name: "Bruno", kind: "person", color: "" };
const DESIGN = { ref: "agent:12", name: "Design", kind: "agent", color: "blue" };
const DEV = { ref: "agent:2", name: "Dev", kind: "agent", color: "orange" };

describe("queryAt", () => {
  it("opens at an @ at the start, after a space or a line break, or after (", () => {
    assert.deepEqual(mentions.queryAt("@de", 3), { start: 0, query: "de" });
    assert.deepEqual(mentions.queryAt("hi @de", 6), { start: 3, query: "de" });
    assert.deepEqual(mentions.queryAt("hi\n@", 4), { start: 3, query: "" });
    assert.deepEqual(mentions.queryAt("(cc @an", 7), { start: 4, query: "an" });
    assert.deepEqual(mentions.queryAt("(@an", 4), { start: 1, query: "an" });
  });

  it("stays shut inside a word, such as an email address", () => {
    assert.equal(mentions.queryAt("ana@de", 6), null);
    assert.equal(mentions.queryAt("x.@de", 5), null);
  });

  it("reads only up to the caret and closes once a space is typed", () => {
    assert.deepEqual(mentions.queryAt("@design rest", 3), { start: 0, query: "de" });
    assert.equal(mentions.queryAt("@de sign", 8), null);
    assert.equal(mentions.queryAt("no at here", 10), null);
  });

  it("never reopens over a written mention", () => {
    assert.equal(mentions.queryAt("@[Dev](agent:2)", 15), null);
    assert.equal(mentions.queryAt("@[De", 4), null);
  });
});

describe("matches", () => {
  const names = (found) => found.map((m) => m.candidate.name);
  const person = (name, id) => ({ ref: `person:${id}`, name, kind: "person", color: "" });
  const agent = (name, id) => ({ ref: `agent:${id}`, name, kind: "agent", color: "" });

  // K352: the input comes as list_mentionable sends it, people then agents,
  // each by name; the query ranks them together.
  it("ranks a name that starts with the query before one that only holds it", () => {
    const found = mentions.matches([person("Maycon", 1), agent("Coordenador", 2)], "co");

    assert.deepEqual(names(found), ["Coordenador", "Maycon"]);
  });

  it("ranks a word of the name that starts with the query second", () => {
    assert.deepEqual(names(mentions.matches([person("Ana Lima", 1), agent("Lia", 2)], "li")), ["Lia", "Ana Lima"]);
    assert.deepEqual(names(mentions.matches([person("Ana Lima", 1), person("Melina", 3)], "li")), [
      "Ana Lima",
      "Melina",
    ]);
    assert.deepEqual(names(mentions.matches([person("Joe.Smith", 1), agent("Ops-smoke", 2)], "sm")), [
      "Joe.Smith",
      "Ops-smoke",
    ]);
  });

  it("keeps people before agents, each in its order, within a rank", () => {
    const found = mentions.matches([person("Andersen", 1), agent("Design", 2), agent("Dev", 3)], "de");
    assert.deepEqual(names(found), ["Design", "Dev", "Andersen"]);

    assert.deepEqual(names(mentions.matches([person("Cora", 1), agent("Coordenador", 2)], "co")), [
      "Cora",
      "Coordenador",
    ]);
  });

  it("cuts at 8 after ranking", () => {
    const people = Array.from({ length: 9 }, (_, i) => person(`Maycon ${i}`, i + 1));

    const found = mentions.matches([...people, agent("Coordenador", 20)], "co");

    assert.equal(found.length, 8);
    assert.equal(found[0].candidate.name, "Coordenador");
  });

  it("ignores case and accents, and marks the hit on the name as written", () => {
    const hit = (found) => found.map((m) => m.candidate.name.slice(m.at, m.at + m.length));

    assert.deepEqual(hit(mentions.matches([person("João", 1)], "joa")), ["Joã"]);
    assert.deepEqual(hit(mentions.matches([person("joao", 1)], "JOÃO")), ["joao"]);
    assert.deepEqual(hit(mentions.matches([person("Ana Sebastião", 1)], "TIAO")), ["tião"]);
    assert.deepEqual(hit(mentions.matches([DESIGN, ANA, DEV, BRUNO], "DE")), ["De", "De"]);
  });

  it("offers everyone for a bare @, people first, at most 8", () => {
    const people = Array.from({ length: 6 }, (_, i) => ({ ...ANA, ref: `person:${i + 1}` }));
    const agents = [DESIGN, DEV, { ...DEV, ref: "agent:9" }];

    const found = mentions.matches([...agents, ...people], "");

    assert.equal(found.length, 8);
    assert.deepEqual(
      found.map((m) => m.candidate.ref),
      ["person:1", "person:2", "person:3", "person:4", "person:5", "person:6", "agent:12", "agent:2"],
    );
    assert.deepEqual(
      found.map((m) => m.length),
      [0, 0, 0, 0, 0, 0, 0, 0],
    );
  });

  it("finds nobody for a query no name holds", () => {
    assert.deepEqual(mentions.matches([ANA, DEV], "zz"), []);
  });
});

describe("insert", () => {
  it("replaces the @ and the query with the token and a space", () => {
    assert.deepEqual(mentions.insert("hi @de, ok", 3, 6, DESIGN), {
      text: "hi @[Design](agent:12) , ok",
      caret: 23,
    });
  });

  it("keeps brackets and line breaks out of the label", () => {
    const odd = { ref: "agent:7", name: "Ops [beta]\nteam", kind: "agent", color: "" };

    assert.equal(mentions.token(odd), "@[Ops beta team](agent:7) ");
    assert.equal(mentions.token({ ...odd, name: "[]" }), "@[agent](agent:7) ");
  });
});

describe("announcements", () => {
  it("says how many match, and who was mentioned", () => {
    assert.equal(mentions.countText(1), "1 suggestion. Up and down to choose, Enter to insert.");
    assert.equal(mentions.countText(3), "3 suggestions. Up and down to choose, Enter to insert.");
    assert.equal(mentions.mentionedText(ANA), "Ana Lima mentioned.");
  });
});

// K231: where the list floats. `anchor` is the @'s box and `list` the list's
// size, in viewport pixels; the list keeps 4px from the @ and 8px from the
// viewport's edges, and `maxHeight` is the room on the side it opens to.
describe("place", () => {
  const DESKTOP = { top: 0, left: 0, width: 1280, height: 800 };

  it("opens right below the @, at its left edge, when there is room", () => {
    const anchor = { top: 100, bottom: 120, left: 50 };

    assert.deepEqual(mentions.place({ anchor, list: { width: 340, height: 200 }, viewport: DESKTOP }), {
      top: 124,
      left: 50,
      maxHeight: 668,
      side: "below",
    });
  });

  it("flips above the @ when the room below is short and above is bigger", () => {
    const anchor = { top: 700, bottom: 720, left: 50 };

    assert.deepEqual(mentions.place({ anchor, list: { width: 340, height: 200 }, viewport: DESKTOP }), {
      top: 496,
      left: 50,
      maxHeight: 688,
      side: "above",
    });
  });

  it("fitting on neither side, takes the bigger one and shrinks to it", () => {
    const short = { top: 0, left: 0, width: 1280, height: 400 };
    const list = { width: 340, height: 300 };

    assert.deepEqual(mentions.place({ anchor: { top: 150, bottom: 170, left: 50 }, list, viewport: short }), {
      top: 174,
      left: 50,
      maxHeight: 218,
      side: "below",
    });
    assert.deepEqual(mentions.place({ anchor: { top: 250, bottom: 270, left: 50 }, list, viewport: short }), {
      top: 8,
      left: 50,
      maxHeight: 238,
      side: "above",
    });
  });

  it("keeps the list inside the viewport sideways", () => {
    const list = { width: 340, height: 200 };
    const at = (left) => mentions.place({ anchor: { top: 100, bottom: 120, left }, list, viewport: DESKTOP }).left;

    assert.equal(at(1100), 932);
    assert.equal(at(2), 8);
  });

  it("on a phone the full-width list sits 8px from the left", () => {
    const phone = { top: 0, left: 0, width: 360, height: 640 };
    const anchor = { top: 100, bottom: 120, left: 200 };

    assert.equal(mentions.place({ anchor, list: { width: 344, height: 200 }, viewport: phone }).left, 8);
  });

  // K297: on a phone the keyboard (or a zoom) leaves only part of the
  // layout viewport visible; `viewport` is that visible box, in the same
  // coordinates as the @, so the list never opens under the top edge.
  it("above the @, stops at the top of the visible box, not of the page", () => {
    const keyboard = { top: 300, left: 0, width: 390, height: 340 };
    const anchor = { top: 560, bottom: 580, left: 50 };

    assert.deepEqual(mentions.place({ anchor, list: { width: 374, height: 300 }, viewport: keyboard }), {
      top: 308,
      left: 8,
      maxHeight: 248,
      side: "above",
    });
  });

  it("below the @, stops at the bottom of the visible box", () => {
    const keyboard = { top: 200, left: 0, width: 390, height: 340 };
    const anchor = { top: 230, bottom: 250, left: 50 };

    assert.deepEqual(mentions.place({ anchor, list: { width: 374, height: 300 }, viewport: keyboard }), {
      top: 254,
      left: 8,
      maxHeight: 278,
      side: "below",
    });
  });

  it("sideways, stays inside the visible box when it is scrolled right", () => {
    const zoomed = { top: 0, left: 100, width: 300, height: 600 };
    const at = (left) => mentions.place({ anchor: { top: 100, bottom: 120, left }, list: { width: 200, height: 100 }, viewport: zoomed }).left;

    assert.equal(at(20), 108);
    assert.equal(at(350), 192);
  });

  // K234: the side chosen when the list opened is kept while it filters, so
  // the list never jumps across the @; its edge at the @ stays put.
  it("kept above, a list that would fit below stays above, its bottom at the @", () => {
    const anchor = { top: 700, bottom: 720, left: 50 };

    assert.deepEqual(mentions.place({ anchor, list: { width: 340, height: 40 }, viewport: DESKTOP, side: "above" }), {
      top: 656,
      left: 50,
      maxHeight: 688,
      side: "above",
    });
  });

  it("kept below, a list taller than the room below shrinks to it instead of flipping", () => {
    const anchor = { top: 600, bottom: 620, left: 50 };

    assert.deepEqual(mentions.place({ anchor, list: { width: 340, height: 300 }, viewport: DESKTOP, side: "below" }), {
      top: 624,
      left: 50,
      maxHeight: 168,
      side: "below",
    });
  });

  it("flips the kept side when it has less room than one option", () => {
    const list = { width: 340, height: 200 };

    assert.deepEqual(mentions.place({ anchor: { top: 40, bottom: 60, left: 50 }, list, viewport: DESKTOP, side: "above" }), {
      top: 64,
      left: 50,
      maxHeight: 728,
      side: "below",
    });
    assert.deepEqual(mentions.place({ anchor: { top: 730, bottom: 750, left: 50 }, list, viewport: DESKTOP, side: "below" }), {
      top: 526,
      left: 50,
      maxHeight: 718,
      side: "above",
    });
  });
});

// K297: the box of the layout viewport the person sees. iOS keeps fixed
// boxes and getBoundingClientRect on the layout viewport while the keyboard
// or a zoom shows only part of it (window.visualViewport).
describe("visibleBox", () => {
  const layout = { width: 390, height: 664 };

  it("without a visual viewport, is the whole layout viewport", () => {
    assert.deepEqual(mentions.visibleBox(null, layout), { top: 0, left: 0, width: 390, height: 664 });
  });

  it("with the keyboard open and the page scrolled, is the part above the keyboard", () => {
    const view = { offsetTop: 250, offsetLeft: 0, width: 390, height: 336 };

    assert.deepEqual(mentions.visibleBox(view, layout), { top: 250, left: 0, width: 390, height: 336 });
  });

  it("never reaches past the layout viewport", () => {
    const view = { offsetTop: 400, offsetLeft: 200, width: 390, height: 400 };

    assert.deepEqual(mentions.visibleBox(view, layout), { top: 400, left: 200, width: 190, height: 264 });
  });
});
