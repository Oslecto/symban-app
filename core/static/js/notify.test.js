// The open board's notifications (K232.2, K241): what is new since the
// cursor, the first read that only records the base, and the words. The
// browser side (lock, Notification, sound) is proved in a browser.
const { describe, it, beforeEach, afterEach, mock } = require("node:test");
const assert = require("node:assert/strict");
const notify = require("./notify.js");

// The board's answer (K241): every mention of the person and every open
// request on any card of the board.
const board = (mentions, approvals = []) => ({
  board_id: 2,
  board_name: "Sales",
  sound: true,
  mentions,
  approvals: [].concat(approvals),
});
const mention = (id, author = "Ana", preview = "@Mia look", task = 7) => ({
  id,
  task_id: task,
  task_key: `K${225 + task}`,
  task_title: task === 7 ? "Browser notifications" : "Other card",
  author,
  preview,
  url: `/t/${task}/#entry-${id}`,
});
const approval = (id, question = "Ship it?", task = 7) => ({
  id,
  task_id: task,
  task_key: `K${225 + task}`,
  task_title: task === 7 ? "Browser notifications" : "Other card",
  agent: "Design",
  question,
  url: `/t/${task}/`,
});

describe("baseline", () => {
  it("records what the card already has, so none of it notifies", () => {
    const data = board([mention(12), mention(9)], approval(4));

    assert.deepEqual(notify.baseline(null, data), { m: 12, a: 4 });
    assert.deepEqual(notify.newEvents(notify.baseline(null, data), data).events, []);
  });

  it("never moves a stored cursor back", () => {
    assert.deepEqual(notify.baseline({ m: 20, a: 5 }, board([mention(12)], approval(4))), {
      m: 20,
      a: 5,
    });
  });

  it("starts at zero on an empty card", () => {
    assert.deepEqual(notify.baseline(null, board([])), { m: 0, a: 0 });
  });
});

describe("newEvents", () => {
  it("lists what came after the cursor, oldest first, and moves the cursor past it", () => {
    const data = board([mention(15), mention(13), mention(12)], approval(6));

    const { cursor, events } = notify.newEvents({ m: 12, a: 4 }, data);

    assert.deepEqual(cursor, { m: 15, a: 6 });
    assert.deepEqual(
      events.map((event) => event.tag),
      ["mention-13", "mention-15", "approval-6"],
    );
  });

  it("reads nothing new twice", () => {
    const data = board([mention(15)], approval(6));
    const first = notify.newEvents({ m: 12, a: 4 }, data);

    assert.deepEqual(notify.newEvents(first.cursor, data), { cursor: { m: 15, a: 6 }, events: [] });
  });

  it("does not bring back a request already seen", () => {
    assert.deepEqual(notify.newEvents({ m: 0, a: 6 }, board([], approval(6))).events, []);
  });
});

describe("message", () => {
  it("says who mentioned you, on which card, with the comment cut to 100", () => {
    const long = "x".repeat(120);
    const data = board([mention(13, "Ana", long)]);
    const { events } = notify.newEvents({ m: 12, a: 0 }, data);

    assert.deepEqual(notify.message(data, events), {
      title: "Ana mentioned you",
      body: `K232 · Browser notifications\n${"x".repeat(99)}…`,
      tag: "mention-13",
      anchor: "entry-13",
      url: "/t/7/#entry-13",
      taskId: 7,
    });
  });

  it("says which agent asks for your approval, with the question", () => {
    const data = board([], approval(6, "Merge #312?"));
    const { events } = notify.newEvents({ m: 0, a: 0 }, data);

    assert.deepEqual(notify.message(data, events), {
      title: "Design needs your approval",
      body: "K232 · Browser notifications\nMerge #312?",
      tag: "approval-6",
      anchor: "task-wait-slot",
      url: "/t/7/",
      taskId: 7,
    });
  });

  it("groups more than one into 'N new on <board>', opening the newest one's card", () => {
    const data = board([mention(15, "Ana", "@Mia look", 8), mention(13)], approval(6));
    const { events } = notify.newEvents({ m: 12, a: 0 }, data);

    assert.deepEqual(notify.message(data, events), {
      title: "3 new on Sales",
      body: "K232 · Browser notifications\nK233 · Other card",
      tag: "board-2-15-6",
      anchor: "task-wait-slot",
      url: "/t/7/",
      taskId: 7,
    });
  });
});

describe("cursorKey", () => {
  it("is per person and per board", () => {
    assert.equal(notify.cursorKey("3", 2), "symban-notify-3-board-2");
  });
});

describe("decide", () => {
  const base = {
    sound: true,
    browser: true,
    permission: "granted",
    visibility: "hidden",
    focused: false,
  };

  it("chimes whenever the sound is on: tab in front or not, any permission", () => {
    for (const visibility of ["visible", "hidden"]) {
      for (const permission of ["granted", "default", "denied", "unsupported"]) {
        assert.deepEqual(
          notify.decide({ ...base, browser: false, permission, visibility, focused: true }),
          { chime: true, notification: false },
        );
      }
    }
  });

  it("shows a notification only when on, allowed and the tab is in the background", () => {
    assert.deepEqual(notify.decide(base), { chime: true, notification: true });
    assert.deepEqual(notify.decide({ ...base, sound: false }), {
      chime: false,
      notification: true,
    });
    assert.deepEqual(notify.decide({ ...base, visibility: "visible", focused: true }), {
      chime: true,
      notification: false,
    });
    assert.deepEqual(notify.decide({ ...base, permission: "default" }), {
      chime: true,
      notification: false,
    });
    assert.deepEqual(notify.decide({ ...base, browser: false, sound: false }), {
      chime: false,
      notification: false,
    });
  });
});

describe("shouldShow", () => {
  it("notifies only with the tab hidden or without focus", () => {
    assert.equal(notify.shouldShow("visible", true), false);
    assert.equal(notify.shouldShow("visible", false), true);
    assert.equal(notify.shouldShow("hidden", true), true);
  });
});

// start() on a board page (K238, K241): fake document, window, fetch,
// locks and clock, the real read. No card needs to be open.
describe("start", () => {
  const EVERY = 30000;
  const SETTLE = 300;

  // One person's browser: storage and locks shared by its tabs. A lock
  // runs its holders one after the other, as navigator.locks does.
  function fakeBrowser() {
    const storage = new Map();
    const held = new Map();
    const locks = {
      request(name, ...args) {
        const work = args[args.length - 1];
        const options = args.length > 1 ? args[0] : {};
        const before = held.get(name);
        if (options.ifAvailable && before) return Promise.resolve(work(null));
        const run = (before || Promise.resolve()).then(() => work({ name }));
        const after = run.catch(() => undefined);
        held.set(name, after);
        after.then(() => {
          if (held.get(name) === after) held.delete(name);
        });
        return run;
      },
    };
    return { storage, locks };
  }

  // The server's answer for the card: change `server.answer` as events
  // land. While `server.hold` is set, answers wait for `server.release()`.
  function fakeServer(answer) {
    const server = { answer, held: [], hold: false };
    server.fetch = () => {
      const [status, body] = server.answer;
      const reply = { status, json: async () => body };
      if (!server.hold) return Promise.resolve(reply);
      return new Promise((done) => server.held.push(() => done(reply)));
    };
    server.release = () => server.held.splice(0).forEach((done) => done());
    return server;
  }

  function fakePage({
    browser = fakeBrowser(),
    server,
    permission = "granted",
    visibility = "hidden",
    focused = false,
    socket = true,
    seen = null,
  }) {
    const shown = [];
    const plays = [];
    const unlocks = [];
    const listeners = {};
    if (seen) browser.storage.set(notify.cursorKey("3", "2"), JSON.stringify(seen));
    const root = {
      localStorage: {
        getItem: (key) => browser.storage.get(key) ?? null,
        setItem: (key, value) => browser.storage.set(key, value),
      },
      navigator: { locks: browser.locks },
      fetch: () => server.fetch(),
      SymbanChime: {
        ready: () => true,
        play: () => {
          plays.push(true);
          return Promise.resolve(true);
        },
        unlock: () => {
          unlocks.push(true);
          return Promise.resolve(true);
        },
      },
    };
    if (permission !== "unsupported") {
      root.Notification = class {
        static permission = permission;
        constructor(title, options) {
          shown.push({ title, ...options });
        }
      };
    }
    const doc = {
      defaultView: root,
      currentScript: {
        dataset: { person: "3", icon: "/icon.png", board: "2", url: "/b/2/notifications/" },
      },
      visibilityState: visibility,
      hasFocus: () => focused,
      querySelector: (selector) => {
        if (selector.includes("data-live-socket")) return socket ? {} : null;
        return null; // no card open: the board alone is enough (K241)
      },
      addEventListener: (type, listener) => {
        (listeners[type] ||= []).push(listener);
      },
      getElementById: () => null,
    };
    const fire = (type) => (listeners[type] || []).forEach((listener) => listener({ type }));
    return { doc, root, shown, plays, unlocks, fire };
  }

  const on = (data, browser = true) => [200, { ...data, browser }];

  async function settle() {
    for (let i = 0; i < 10; i += 1) await new Promise((done) => setImmediate(done));
  }

  async function wait(ms) {
    mock.timers.tick(ms);
    await settle();
  }

  async function opened(page) {
    notify.start(page.doc);
    await settle();
  }

  beforeEach(() => mock.timers.enable({ apis: ["setInterval", "setTimeout"] }));
  afterEach(() => mock.timers.reset());

  it("notifies once the person turns notifications on after the board opened", async () => {
    const server = fakeServer([204, null]); // opened while still off
    const page = fakePage({ server });
    await opened(page);

    server.answer = on(board([])); // turned on in the Account tab: the base
    await wait(EVERY);
    server.answer = on(board([mention(12)])); // an agent mentions them
    await wait(EVERY);

    assert.deepEqual(
      page.shown.map((note) => note.title),
      ["Ana mentioned you"],
    );
  });

  it("notifies once this browser grants permission after the board opened", async () => {
    const server = fakeServer(on(board([])));
    const page = fakePage({ server, permission: "default" });
    await opened(page);

    page.root.Notification.permission = "granted";
    server.answer = on(board([mention(12)]));
    await wait(EVERY);

    assert.deepEqual(
      page.shown.map((note) => note.title),
      ["Ana mentioned you"],
    );
  });

  it("shows nothing while this browser has not granted permission", async () => {
    const quiet = (data) => [200, { ...data, browser: true, sound: false }];
    const server = fakeServer(quiet(board([])));
    const page = fakePage({ server, permission: "default" });
    await opened(page);

    server.answer = quiet(board([mention(12)]));
    await wait(EVERY);

    assert.deepEqual([page.shown, page.plays], [[], []]);
  });

  it("never alerts about what was on the board before its first answer", async () => {
    const server = fakeServer([204, null]);
    const page = fakePage({ server, seen: { m: 5, a: 0 } }); // an earlier visit, in this browser
    await opened(page);

    server.answer = on(board([mention(12)], approval(4)));
    await wait(EVERY);
    await wait(EVERY);

    assert.deepEqual([page.shown, page.plays], [[], []]);
  });

  // K238.2, K241: the board's socket says something changed in the
  // workspace; the board is read at once, not at the next 30 s, with no
  // card open.
  it("chimes right after a board change, tab in front, with no notifications at all", async () => {
    const server = fakeServer(on(board([]), false));
    const page = fakePage({
      server,
      permission: "unsupported",
      visibility: "visible",
      focused: true,
    });
    await opened(page);

    server.answer = on(board([mention(12)]), false);
    page.fire("symban:board-changed");
    await wait(SETTLE);

    assert.deepEqual([page.plays.length, page.shown], [1, []]);
  });

  it("chimes and shows a silent notification on a board change with the tab hidden", async () => {
    const server = fakeServer(on(board([])));
    const page = fakePage({ server });
    await opened(page);

    server.answer = on(board([], approval(6)));
    page.fire("symban:board-changed");
    await wait(SETTLE);

    assert.equal(page.plays.length, 1);
    assert.deepEqual(
      page.shown.map((note) => [note.title, note.silent]),
      [["Design needs your approval", true]],
    );
  });

  it("lets the notification make its own sound when the chime cannot play", async () => {
    const server = fakeServer(on(board([])));
    const page = fakePage({ server });
    page.root.SymbanChime.ready = () => false; // no touch on the page yet
    await opened(page);

    server.answer = on(board([mention(12)]));
    page.fire("symban:board-changed");
    await wait(SETTLE);

    assert.deepEqual(page.plays, []);
    assert.deepEqual(
      page.shown.map((note) => note.silent),
      [false],
    );
  });

  it("chimes once for a burst of board changes and the poll after them", async () => {
    const server = fakeServer(on(board([]), false));
    const page = fakePage({ server, visibility: "visible", focused: true });
    await opened(page);

    server.answer = on(board([mention(12)]), false);
    page.fire("symban:board-changed");
    page.fire("symban:board-changed");
    await wait(SETTLE);
    page.fire("symban:board-changed");
    await wait(EVERY);

    assert.equal(page.plays.length, 1);
  });

  it("alerts in one tab only when two have the board open", async () => {
    const browser = fakeBrowser();
    const server = fakeServer(on(board([])));
    const first = fakePage({ browser, server });
    const second = fakePage({ browser, server });
    await opened(first);
    await opened(second);

    server.answer = on(board([mention(12)]));
    first.fire("symban:board-changed");
    second.fire("symban:board-changed");
    await wait(SETTLE);
    await wait(EVERY);

    assert.equal(first.plays.length + second.plays.length, 1);
    assert.equal(first.shown.length + second.shown.length, 1);
  });

  it("does not lose an event that lands while another tab is reading", async () => {
    const browser = fakeBrowser();
    const server = fakeServer(on(board([]), false));
    const first = fakePage({ browser, server, visibility: "visible", focused: true });
    const second = fakePage({ browser, server, visibility: "visible", focused: true });
    await opened(first);
    await opened(second);

    server.hold = true;
    first.fire("symban:board-changed"); // reads the card before the mention
    await wait(SETTLE);
    server.answer = on(board([mention(12)]), false);
    server.hold = false;
    second.fire("symban:board-changed"); // the mention's own change
    await wait(SETTLE);
    server.release();
    await settle();

    assert.equal(first.plays.length + second.plays.length, 1);
  });

  it("reads every 5 s with the tab in front and no socket", async () => {
    const server = fakeServer(on(board([]), false));
    const page = fakePage({ server, socket: false, visibility: "visible", focused: true });
    await opened(page);

    server.answer = on(board([mention(12)]), false);
    await wait(5000);

    assert.equal(page.plays.length, 1);
  });

  it("waits for the 30 s poll with a socket and no board change", async () => {
    const server = fakeServer(on(board([]), false));
    const page = fakePage({ server, visibility: "visible", focused: true });
    await opened(page);

    server.answer = on(board([mention(12)]), false);
    await wait(EVERY - 5000);
    const early = page.plays.length;
    await wait(5000);

    assert.deepEqual([early, page.plays.length], [0, 1]);
  });

  it("chimes for a mention on any card of the board, the tab hidden", async () => {
    const server = fakeServer(on(board([mention(12)], approval(4))));
    const page = fakePage({ server });
    await opened(page);

    server.answer = on(
      board([mention(13, "Ana", "@Mia here", 8), mention(12)], [approval(4), approval(9, "Go?", 8)]),
    );
    page.fire("symban:board-changed");
    await wait(SETTLE);

    assert.equal(page.plays.length, 1);
    assert.deepEqual(
      page.shown.map((note) => note.title),
      ["2 new on Sales"],
    );
  });

  it("unlocks the sound on a key press as well as a pointer press", async () => {
    const page = fakePage({ server: fakeServer([204, null]) });
    await opened(page);

    page.fire("keydown");
    page.fire("pointerdown");

    assert.equal(page.unlocks.length, 2);
  });

  it("says it is listening only while the open board answers", async () => {
    const server = fakeServer([204, null]);
    const page = fakePage({ server });
    await opened(page);
    const off = notify.listening();

    server.answer = on(board([]), false);
    await wait(EVERY);

    assert.deepEqual([off, notify.listening()], [false, true]);
  });
});
