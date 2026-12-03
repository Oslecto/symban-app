// The draft store's rules (K359.1, Design on K359, comment 18420). The DOM
// wiring (hint, Discard, Undo, post, the description's notice) is proved in
// a browser by apps/tasks/test_e2e_drafts.py and
// test_e2e_description_draft.py; these are the key, the age, what is kept,
// what expires, what sign-out removes and when a description draft is
// already saved or out of date (K367 items 61 and 62).
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const drafts = require("./drafts.js");

const DAY = 86400000;

// localStorage's surface, over a Map.
function memoryStorage(entries = {}) {
  const map = new Map(Object.entries(entries));
  return {
    get length() {
      return map.size;
    },
    key: (i) => [...map.keys()][i] ?? null,
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: (k) => map.delete(k),
    keys: () => [...map.keys()].sort(),
  };
}

// What a private window or blocked site data does: every call throws.
const blocked = {
  get length() {
    throw new Error("SecurityError");
  },
  key() {
    throw new Error("SecurityError");
  },
  getItem() {
    throw new Error("SecurityError");
  },
  setItem() {
    throw new Error("QuotaExceededError");
  },
  removeItem() {
    throw new Error("SecurityError");
  },
};

describe("draft key", () => {
  it("is per person, card and field, versioned", () => {
    assert.equal(drafts.key(7, 1458, "comment"), "symban:draft:v1:7:1458:comment");
  });
});

describe("saving and reading a draft", () => {
  it("keeps the text with the time it was saved", () => {
    const storage = memoryStorage();
    assert.equal(drafts.save(storage, "k", "half a thought", 1000), true);
    assert.deepEqual(drafts.read(storage, "k"), { text: "half a thought", saved_at: 1000 });
  });

  it("keeps what else the field needs beside the text (the description's base)", () => {
    const storage = memoryStorage();
    assert.equal(drafts.save(storage, "k", "new text", 1000, { base: "old text" }), true);
    assert.deepEqual(drafts.read(storage, "k"), { text: "new text", saved_at: 1000, base: "old text" });
  });

  it("removes the draft when the text is blank, and says nothing was kept", () => {
    const storage = memoryStorage({ k: JSON.stringify({ text: "old", saved_at: 1 }) });
    assert.equal(drafts.save(storage, "k", "  \n ", 2000), false);
    assert.equal(storage.getItem("k"), null);
  });

  it("reads a broken or empty value as no draft", () => {
    const storage = memoryStorage({ a: "{not json", b: JSON.stringify({ text: "", saved_at: 1 }) });
    assert.equal(drafts.read(storage, "a"), null);
    assert.equal(drafts.read(storage, "b"), null);
    assert.equal(drafts.read(storage, "missing"), null);
  });

  it("removes one draft", () => {
    const storage = memoryStorage({ k: JSON.stringify({ text: "x", saved_at: 1 }), other: "1" });
    drafts.remove(storage, "k");
    assert.deepEqual(storage.keys(), ["other"]);
  });

  it("never throws without storage: the field works as before", () => {
    assert.equal(drafts.save(blocked, "k", "text", 1), false);
    assert.equal(drafts.read(blocked, "k"), null);
    assert.doesNotThrow(() => drafts.remove(blocked, "k"));
    assert.doesNotThrow(() => drafts.sweep(blocked, 1));
    assert.doesNotThrow(() => drafts.clearPerson(blocked, 7));
    assert.equal(drafts.save(null, "k", "text", 1), false);
    assert.equal(drafts.read(null, "k"), null);
  });
});

describe("how old a draft reads", () => {
  const now = 10 * DAY;
  it("says just now, minutes, hours and days", () => {
    assert.equal(drafts.ago(now - 20000, now), "just now");
    assert.equal(drafts.ago(now - 60000, now), "1 min ago");
    assert.equal(drafts.ago(now - 45 * 60000, now), "45 min ago");
    assert.equal(drafts.ago(now - 2 * 3600000, now), "2 h ago");
    assert.equal(drafts.ago(now - DAY, now), "1 day ago");
    assert.equal(drafts.ago(now - 3 * DAY, now), "3 days ago");
  });
});

describe("sweeping old drafts", () => {
  const now = 100 * DAY;
  const draft = (age) => JSON.stringify({ text: "t", saved_at: now - age });

  it("drops drafts older than 30 days and keeps the rest", () => {
    const storage = memoryStorage({
      "symban:draft:v1:7:1:comment": draft(31 * DAY),
      "symban:draft:v1:7:2:comment": draft(29 * DAY),
      "symban:draft:v1:8:3:comment": draft(40 * DAY),
      "symban:notify:7:1": "{}",
    });
    drafts.sweep(storage, now);
    assert.deepEqual(storage.keys(), ["symban:draft:v1:7:2:comment", "symban:notify:7:1"]);
  });

  it("keeps only the newest 50 drafts in the browser", () => {
    const entries = {};
    for (let i = 1; i <= 52; i++) entries[`symban:draft:v1:7:${i}:comment`] = draft(i * 60000);
    const storage = memoryStorage(entries);
    drafts.sweep(storage, now);
    const left = storage.keys();
    assert.equal(left.length, 50);
    assert.ok(!left.includes("symban:draft:v1:7:51:comment"));
    assert.ok(!left.includes("symban:draft:v1:7:52:comment"));
  });

  it("drops a draft it cannot read", () => {
    const storage = memoryStorage({ "symban:draft:v1:7:1:comment": "{broken" });
    drafts.sweep(storage, now);
    assert.deepEqual(storage.keys(), []);
  });
});

describe("signing out", () => {
  it("removes only that person's drafts", () => {
    const storage = memoryStorage({
      "symban:draft:v1:7:1:comment": "{}",
      "symban:draft:v1:7:2:comment": "{}",
      "symban:draft:v1:70:3:comment": "{}",
      "symban:draft:v1:8:1:comment": "{}",
      "symban:notify:7:1": "{}",
    });
    drafts.clearPerson(storage, 7);
    assert.deepEqual(storage.keys(), [
      "symban:draft:v1:70:3:comment",
      "symban:draft:v1:8:1:comment",
      "symban:notify:7:1",
    ]);
  });
});

describe("answer drafts of a request no longer open (K359.3)", () => {
  const keys = {
    "symban:draft:v1:7:5:answer:10": "{}",
    "symban:draft:v1:7:5:answer:11": "{}",
    "symban:draft:v1:7:5:comment": "{}",
    "symban:draft:v1:7:55:answer:10": "{}",
    "symban:draft:v1:8:5:answer:10": "{}",
  };

  it("removes the card's answers to any other request than the open one", () => {
    const storage = memoryStorage(keys);
    drafts.dropStaleAnswers(storage, 7, 5, "11");
    assert.deepEqual(storage.keys(), [
      "symban:draft:v1:7:55:answer:10",
      "symban:draft:v1:7:5:answer:11",
      "symban:draft:v1:7:5:comment",
      "symban:draft:v1:8:5:answer:10",
    ]);
  });

  it("removes all the card's answers when no request is open", () => {
    const storage = memoryStorage(keys);
    drafts.dropStaleAnswers(storage, 7, 5, null);
    assert.deepEqual(storage.keys(), [
      "symban:draft:v1:7:55:answer:10",
      "symban:draft:v1:7:5:comment",
      "symban:draft:v1:8:5:answer:10",
    ]);
  });

  it("never throws without storage", () => {
    assert.doesNotThrow(() => drafts.dropStaleAnswers(blocked, 7, 5, null));
  });
});

describe("whether a card has a draft (K359.3)", () => {
  it("is per person and card, any field", () => {
    const storage = memoryStorage({
      "symban:draft:v1:7:5:answer:10": JSON.stringify({ text: "ok", saved_at: 1 }),
      "symban:draft:v1:7:55:comment": "{broken",
    });
    assert.equal(drafts.hasDraft(storage, 7, 5), true);
    assert.equal(drafts.hasDraft(storage, 7, 55), false);
    assert.equal(drafts.hasDraft(storage, 8, 5), false);
    assert.equal(drafts.hasDraft(storage, 7, 50), false);
    assert.equal(drafts.hasDraft(blocked, 7, 5), false);
  });
});

describe("a description draft against the saved description (K359.2)", () => {
  const SAVED = "Ship on Monday.";

  it("is already saved when its text is the description, outer whitespace aside", () => {
    // Leaving the page saved it and the answer that removes it never came.
    assert.equal(drafts.isSavedDescription(SAVED, SAVED), true);
    // The server strips the description: a trailing Enter is still saved.
    assert.equal(drafts.isSavedDescription(`${SAVED}\n`, SAVED), true);
    assert.equal(drafts.isSavedDescription(`  ${SAVED}`, `${SAVED}\n`), true);
  });

  it("is a draft when its text differs from the description", () => {
    assert.equal(drafts.isSavedDescription("Ship on Monday, after the dry run.", SAVED), false);
    assert.equal(drafts.isSavedDescription("Ship on monday.", SAVED), false);
  });

  it("conflicts only when the description changed since the draft began", () => {
    const draft = { text: "Ship on Monday, after the dry run.", saved_at: 1, base: SAVED };
    assert.equal(drafts.changedSince(draft, "Ship on Tuesday: Monday is a holiday."), true);
    assert.equal(drafts.changedSince(draft, SAVED), false);
  });

  it("never conflicts without a base (a comment or an answer draft)", () => {
    assert.equal(drafts.changedSince({ text: "Looks right.", saved_at: 1 }, SAVED), false);
  });
});
