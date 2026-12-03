// Behaviour of the board's live motion (K159). A minimal DOM stands in for
// the browser: the assertions are about the card node, the skip rules and
// the motion parameters, which is as far as this harness can see.
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const motion = require("./motion.js");

const COLUMN_PITCH = 300;
const CARD_WIDTH = 240;
const CARD_HEIGHT = 96;
const CARD_TOP = 40;
const CARD_GAP = 110;

class TextNode {
  constructor(doc, value) {
    this.ownerDocument = doc;
    this.nodeType = 3;
    this.nodeValue = String(value);
    this.parentNode = null;
    this.childNodes = [];
  }

  get textContent() {
    return this.nodeValue;
  }

  set textContent(value) {
    this.nodeValue = String(value);
  }

  cloneNode() {
    return new TextNode(this.ownerDocument, this.nodeValue);
  }

  remove() {
    this.parentNode?._unlink(this);
  }
}

class ClassList {
  constructor(el) {
    this.el = el;
  }

  _values() {
    return new Set((this.el.getAttribute("class") || "").split(/\s+/).filter(Boolean));
  }

  _write(values) {
    this.el.setAttribute("class", [...values].join(" "));
  }

  add(...names) {
    const values = this._values();
    for (const name of names) values.add(name);
    this._write(values);
  }

  remove(...names) {
    const values = this._values();
    for (const name of names) values.delete(name);
    this._write(values);
  }

  contains(name) {
    return this._values().has(name);
  }
}

class Element {
  constructor(doc, tag) {
    this.ownerDocument = doc;
    this.nodeType = 1;
    this.tagName = String(tag).toUpperCase();
    this.parentNode = null;
    this.childNodes = [];
    this.attrs = new Map();
    this._style = {};
    this._anims = [];
    this.classList = new ClassList(this);
    this._viewWidth = 1280;
    this._viewHeight = 800;
  }

  get id() {
    return this.getAttribute("id") || "";
  }

  set id(value) {
    this.setAttribute("id", value);
  }

  get hidden() {
    return this.hasAttribute("hidden");
  }

  set hidden(value) {
    if (value) this.setAttribute("hidden", "");
    else this.removeAttribute("hidden");
  }

  get className() {
    return this.getAttribute("class") || "";
  }

  set className(value) {
    this.setAttribute("class", value);
  }

  get style() {
    const el = this;
    return new Proxy(this._style, {
      get(map, key) {
        return map[key] ?? "";
      },
      set(map, key, value) {
        map[key] = String(value);
        return true;
      },
    });
  }

  get dataset() {
    const el = this;
    return new Proxy(
      {},
      {
        get(_target, key) {
          const name = dataName(key);
          return el.hasAttribute(name) ? el.getAttribute(name) : undefined;
        },
        set(_target, key, value) {
          el.setAttribute(dataName(key), value);
          return true;
        },
      },
    );
  }

  get children() {
    return this.childNodes.filter((node) => node.nodeType === 1);
  }

  get parentElement() {
    return this.parentNode && this.parentNode.nodeType === 1 ? this.parentNode : null;
  }

  get isConnected() {
    let node = this;
    while (node) {
      if (node.nodeType === 9) return true;
      node = node.parentNode;
    }
    return false;
  }

  get textContent() {
    return this.childNodes.map((node) => node.textContent).join("");
  }

  set textContent(value) {
    for (const node of this.childNodes) node.parentNode = null;
    const text = new TextNode(this.ownerDocument, value);
    text.parentNode = this;
    this.childNodes = [text];
  }

  get offsetHeight() {
    return this.getBoundingClientRect().height;
  }

  get offsetWidth() {
    return this.getBoundingClientRect().width;
  }

  setAttribute(name, value) {
    this.attrs.set(name, String(value));
  }

  getAttribute(name) {
    return this.attrs.has(name) ? this.attrs.get(name) : null;
  }

  hasAttribute(name) {
    return this.attrs.has(name);
  }

  removeAttribute(name) {
    this.attrs.delete(name);
  }

  getAttributeNames() {
    return [...this.attrs.keys()];
  }

  get attributes() {
    return [...this.attrs].map(([name, value]) => ({ name, value }));
  }

  append(...nodes) {
    for (const node of nodes) this.insertBefore(node, null);
  }

  insertBefore(node, ref) {
    if (node.parentNode) node.parentNode._unlink(node);
    node.parentNode = this;
    const index = ref ? this.childNodes.indexOf(ref) : -1;
    if (index >= 0) this.childNodes.splice(index, 0, node);
    else this.childNodes.push(node);
  }

  replaceChildren(...nodes) {
    for (const node of this.childNodes) node.parentNode = null;
    this.childNodes = [];
    this.append(...nodes);
  }

  remove() {
    this.parentNode?._unlink(this);
  }

  replaceWith(...nodes) {
    const parent = this.parentNode;
    if (!parent) return;
    for (const node of nodes) parent.insertBefore(node, this);
    this.remove();
  }

  _unlink(node) {
    const index = this.childNodes.indexOf(node);
    if (index >= 0) this.childNodes.splice(index, 1);
    if (node.parentNode === this) node.parentNode = null;
  }

  cloneNode(deep) {
    return this.ownerDocument.importNode(this, deep);
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }

  querySelectorAll(selector) {
    return queryAll(this, selector);
  }

  getBoundingClientRect() {
    return rectOf(this);
  }

  animate(keyframes, options) {
    let settled = false;
    let resolve;
    let reject;
    const finished = new Promise((res, rej) => {
      resolve = res;
      reject = rej;
    });
    // playState as in the Web Animations API: a finished animation with
    // fill "forwards" keeps painting its last keyframe until cancelled.
    const anim = {
      keyframes,
      options,
      finished,
      playState: "running",
      cancel() {
        anim.playState = "idle";
        if (settled) return;
        settled = true;
        reject(new Error("cancel"));
      },
      _finish() {
        if (settled) return;
        settled = true;
        anim.playState = "finished";
        resolve();
      },
    };
    this._anims.push(anim);
    return anim;
  }

  focus() {
    this.ownerDocument.activeElement = this;
  }
}

class Document {
  constructor() {
    this.nodeType = 9;
    this.ownerDocument = this;
    this.defaultView = { innerWidth: 2000, innerHeight: 2000 };
    this.activeElement = null;
    this.body = new Element(this, "body");
    this.body.parentNode = this;
  }

  createElement(tag) {
    return new Element(this, tag);
  }

  createTextNode(value) {
    return new TextNode(this, value);
  }

  createElementNS(_ns, tag) {
    return this.createElement(tag);
  }

  importNode(node, deep) {
    if (node.nodeType === 3) return new TextNode(this, node.nodeValue);
    const copy = this.createElement(node.tagName);
    for (const [name, value] of node.attrs) copy.setAttribute(name, value);
    copy._style = { ...node._style };
    copy._viewWidth = node._viewWidth;
    copy._viewHeight = node._viewHeight;
    if (deep) {
      for (const child of node.childNodes) copy.append(this.importNode(child, true));
    }
    return copy;
  }

  getElementById(id) {
    return walk(this.body).find((el) => el.id === id) || null;
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }

  querySelectorAll(selector) {
    return queryAll(this.body, selector);
  }
}

function dataName(key) {
  return "data-" + String(key).replace(/[A-Z]/g, (letter) => "-" + letter.toLowerCase());
}

function walk(node) {
  const found = [];
  function visit(current) {
    for (const child of current.childNodes || []) {
      if (child.nodeType !== 1) continue;
      found.push(child);
      visit(child);
    }
  }
  visit(node);
  return found;
}

function queryAll(root, selector) {
  const attr = selector.match(/^\[([^\]=]+)(?:="([^"]*)")?\]$/);
  if (attr) {
    return walk(root).filter((el) => {
      if (attr[2] === undefined) return el.hasAttribute(attr[1]);
      return el.getAttribute(attr[1]) === attr[2];
    });
  }
  if (selector.startsWith(".")) {
    const name = selector.slice(1);
    return walk(root).filter((el) => el.classList.contains(name));
  }
  const tag = selector.toUpperCase();
  return walk(root).filter((el) => el.tagName === tag);
}

function rectOf(el) {
  if (el.style && el.style.position === "fixed" && el.style.left !== "") {
    const left = parseFloat(el.style.left) || 0;
    const top = parseFloat(el.style.top) || 0;
    const width = parseFloat(el.style.width) || 0;
    const height = parseFloat(el.style.height) || 0;
    return { left, top, width, height, right: left + width, bottom: top + height };
  }
  if (el.id === "board") {
    const width = el._viewWidth;
    const height = el._viewHeight;
    return { left: 0, top: 0, width, height, right: width, bottom: height };
  }
  const section = ancestor(el, (node) => node.hasAttribute("data-column"));
  if (!section) return { left: 0, top: 0, width: 0, height: 0, right: 0, bottom: 0 };
  const columns = section.parentNode.children.filter((node) => node.hasAttribute("data-column"));
  const columnIndex = Math.max(0, columns.indexOf(section));
  const article = el.hasAttribute("data-task") ? el : ancestor(el, (node) => node.hasAttribute("data-task"));
  const list = article ? ancestor(article, (node) => node.hasAttribute("data-cards")) : null;
  const cards = list
    ? list.children.filter((li) => !li.hasAttribute("hidden") && !li.hasAttribute("data-motion-spacer"))
    : [];
  const li = article ? article.parentNode : null;
  const cardIndex = Math.max(0, cards.indexOf(li));
  const left = columnIndex * COLUMN_PITCH;
  const top = CARD_TOP + cardIndex * CARD_GAP;
  if (el.hasAttribute("data-assignee") || el.hasAttribute("data-assignee-overflow")) {
    const row = ancestor(el, (node) => node.hasAttribute("data-assignee-row"));
    const avatars = row
      ? walk(row).filter((node) => node.hasAttribute("data-assignee") || node.hasAttribute("data-assignee-overflow"))
      : [];
    const index = Math.max(0, avatars.indexOf(el));
    const size = 24;
    const avatarLeft = left + 12 + index * 19;
    const avatarTop = top + 36;
    return {
      left: avatarLeft,
      top: avatarTop,
      width: size,
      height: size,
      right: avatarLeft + size,
      bottom: avatarTop + size,
    };
  }
  if (el.classList.contains("avatar-signal")) {
    const host = el.parentNode;
    const hostRect = host ? host.getBoundingClientRect() : { left, top, right: left, bottom: top };
    return {
      left: hostRect.right - 10,
      top: hostRect.bottom - 10,
      width: 12,
      height: 12,
      right: hostRect.right + 2,
      bottom: hostRect.bottom + 2,
    };
  }
  return {
    left,
    top,
    width: CARD_WIDTH,
    height: CARD_HEIGHT,
    right: left + CARD_WIDTH,
    bottom: top + CARD_HEIGHT,
  };
}

function ancestor(node, pred) {
  let current = node;
  while (current) {
    if (current.nodeType === 1 && pred(current)) return current;
    current = current.parentNode;
  }
  return null;
}

function finishAnims(doc) {
  for (const el of walk(doc.body)) {
    for (const anim of el._anims) anim._finish();
  }
}

async function drain(pending, doc) {
  for (let i = 0; i < 40; i += 1) {
    finishAnims(doc);
    await Promise.resolve();
    await new Promise((resolve) => setImmediate(resolve));
  }
  await pending;
}

function card(id, title, extra = {}) {
  return {
    id,
    title,
    agents: extra.agents || [],
    activity: extra.activity || "",
    label: extra.label || "",
    note: extra.note || "",
    overflow: extra.overflow || null,
    labels: extra.labels || "",
    wait: extra.wait || null,
    dep: extra.dep || "",
    chips: extra.chips || null,
  };
}

function cardElement(doc, spec) {
  const li = doc.createElement("li");
  const article = doc.createElement("article");
  article.setAttribute("data-task", spec.id);
  article.setAttribute("data-card", "");
  if (spec.activity) article.setAttribute("data-activity", spec.activity);
  const h3 = doc.createElement("h3");
  const key = doc.createElement("span");
  key.textContent = "K" + spec.id;
  const link = doc.createElement("a");
  link.setAttribute("data-task-link", spec.id);
  link.textContent = spec.title;
  if (spec.labels) {
    const hidden = doc.createElement("span");
    hidden.className = "sr-only";
    hidden.textContent = ". Labels: " + spec.labels;
    link.append(hidden);
  }
  h3.append(key, link);
  const row = doc.createElement("span");
  row.setAttribute("data-assignee-row", "");
  for (const agent of spec.agents) {
    const avatar = doc.createElement("span");
    avatar.setAttribute("data-assignee", agent.id);
    avatar.setAttribute("data-signal", agent.signal || "");
    avatar.textContent = agent.initials || agent.id.slice(-1);
    if (agent.signal) {
      const badge = doc.createElement("span");
      badge.className = "avatar-signal st-" + agent.signal;
      avatar.append(badge);
    }
    row.append(avatar);
  }
  if (spec.overflow) {
    const bubble = doc.createElement("span");
    bubble.setAttribute("data-assignee-overflow", spec.overflow.ids.join(","));
    bubble.setAttribute("data-signal", spec.overflow.signal || "");
    const badge = doc.createElement("span");
    badge.className = "avatar-signal st-" + (spec.overflow.signal || "stopped");
    bubble.append(badge);
    row.append(bubble);
  }
  article.append(h3, row);
  if (spec.dep) {
    const chip = doc.createElement("span");
    chip.setAttribute("data-dependency-chip", spec.dep);
    chip.textContent = "Blocked by K9";
    article.append(chip);
  }
  if (spec.chips) {
    const row = doc.createElement("p");
    row.setAttribute("data-field-chips", "");
    for (const [key, value] of Object.entries(spec.chips)) {
      const chip = doc.createElement("span");
      chip.setAttribute("data-field-chip", key);
      chip.setAttribute("data-field-chip-value", value);
      chip.textContent = value;
      row.append(chip);
    }
    article.append(row);
  }
  if (spec.label) {
    const label = doc.createElement("span");
    label.textContent = spec.label;
    article.append(label);
  }
  if (spec.note) {
    const note = doc.createElement("p");
    note.textContent = spec.note;
    article.append(note);
  }
  if (spec.wait) {
    const box = doc.createElement("section");
    box.setAttribute("data-waitbox", "");
    const question = doc.createElement("p");
    question.setAttribute("data-wait-question", "");
    question.textContent = spec.wait.question;
    const approve = doc.createElement("button");
    approve.setAttribute("data-live-key", "approve-" + spec.wait.id);
    approve.textContent = "Approve";
    box.append(question, approve);
    article.append(box);
  }
  li.append(article);
  return li;
}

// The top bar's "Waiting on you" pill (tasks/_waiting_pill.html) with
// `count` on this board (K161): its amber count, or the neutral pill itself.
function pill(doc, count) {
  const span = doc.createElement("span");
  span.id = "waiting-pill";
  span.setAttribute("data-here", String(count));
  span.setAttribute("data-elsewhere", "0");
  doc.body.append(span);
  if (!count) return span;
  const b = doc.createElement("b");
  b.setAttribute("data-waiting-here", "");
  b.textContent = String(count);
  span.append(b);
  return b;
}

function shadows(anim) {
  return anim.keyframes.map((frame) => frame.boxShadow || "");
}

function board(columns, { viewWidth = 1280 } = {}) {
  const doc = new Document();
  const main = doc.createElement("main");
  main.id = "board";
  main._viewWidth = viewWidth;
  const content = doc.createElement("div");
  content.id = "board-content";
  const cols = doc.createElement("div");
  cols.id = "board-columns";
  for (const column of columns) {
    const section = doc.createElement("section");
    section.setAttribute("data-column", column.id);
    const h2 = doc.createElement("h2");
    const count = doc.createElement("span");
    count.id = "count-" + column.id;
    count.textContent = String(column.count ?? column.cards.length);
    h2.append(count);
    const list = doc.createElement("ol");
    list.setAttribute("data-cards", "");
    for (const spec of column.cards) list.append(cardElement(doc, spec));
    section.append(h2, list);
    cols.append(section);
  }
  content.append(cols);
  main.append(content);
  doc.body.append(main);
  return { doc, content };
}

function ctx(doc, extra = {}) {
  return { sleep: () => Promise.resolve(), doc, ...extra };
}

function article(content, id) {
  return content.querySelector(`[data-task="${id}"]`);
}

function anims(el) {
  return el ? el._anims : [];
}

// The opacity the browser paints: a finished fill-forwards animation still
// wins over the inline style.
function paintedOpacity(el) {
  const held = el._anims.filter(
    (anim) => anim.playState === "finished" && ["forwards", "both"].includes(anim.options?.fill),
  );
  const last = held.at(-1)?.keyframes.at(-1);
  if (last && "opacity" in last) return Number(last.opacity);
  return el.style.opacity === "" || el.style.opacity == null ? 1 : Number(el.style.opacity);
}

describe("motion parameters", () => {
  it("clamps travel to 280–420 ms from distance", () => {
    assert.equal(motion.travelDuration(0), 280);
    assert.equal(motion.travelDuration(400), 300);
    assert.equal(motion.travelDuration(10000), 420);
    assert.ok(motion.travelDuration(300) >= 280 && motion.travelDuration(300) <= 420);
  });

  it("types at no more than 28 ms per character and caps the run at 600 ms", () => {
    const short = motion.typeTiming("Hello");
    const long = motion.typeTiming("x".repeat(100));
    assert.equal(short.fade, 90);
    assert.ok(short.per <= 28);
    assert.ok(short.total <= 600);
    assert.ok(short.fade + short.total <= 690);
    assert.ok(long.per <= 28);
    assert.ok(long.total <= 600);
    assert.ok(long.fade + long.total <= 690);
  });

  it("uses the approved easing curves", () => {
    assert.deepEqual(motion.EASE, {
      enter: "cubic-bezier(.2,.8,.2,1)",
      exit: "cubic-bezier(.4,0,1,1)",
      move: "cubic-bezier(.45,0,.2,1)",
      pop: "cubic-bezier(.34,1.56,.64,1)",
      trace: "ease-in-out",
    });
  });
});

describe("skip rules", () => {
  const before = {
    cards: [
      { id: "1", column: "a", title: "One", agents: [], extra: "" },
      { id: "2", column: "a", title: "Two", agents: [], extra: "" },
      { id: "3", column: "a", title: "Three", agents: [], extra: "" },
    ],
  };

  function titles(next) {
    return {
      cards: before.cards.map((item, index) => ({ ...item, title: next[index] })),
    };
  }

  it("stays quiet for 600 ms after first paint", () => {
    const plan = motion.plan(before, titles(["A", "Two", "Three"]), { now: 100, quietUntil: 600 });
    assert.equal(plan.mode, "instant");
    assert.equal(plan.reason, "quiet");
  });

  it("stays quiet while the tab is hidden and on the apply after a reconnect", () => {
    assert.equal(motion.plan(before, titles(["A", "Two", "Three"]), { now: 5000, hidden: true }).reason, "quiet");
    assert.equal(
      motion.plan(before, titles(["A", "Two", "Three"]), { now: 5000, skipNext: true }).reason,
      "quiet",
    );
  });

  it("skips motion when 3 or more events arrive together", () => {
    const plan = motion.plan(before, titles(["A", "B", "C"]), { now: 5000 });
    assert.equal(plan.mode, "instant");
    assert.equal(plan.reason, "burst");
  });

  it("skips motion when a third event arrives inside 500 ms", () => {
    const plan = motion.plan(before, titles(["A", "Two", "Three"]), {
      now: 1200,
      recent: [1000, 1100],
    });
    assert.equal(plan.reason, "burst");
  });

  it("animates two events and lets the viewer's own change pass without motion", () => {
    const two = motion.plan(before, titles(["A", "B", "Three"]), { now: 5000 });
    assert.equal(two.mode, "animate");
    const own = motion.plan(before, titles(["A", "Two", "Three"]), {
      now: 5000,
      own: new Set(["1"]),
    });
    assert.equal(own.mode, "instant");
    assert.equal(own.events.length, 0);
    const burst = motion.plan(before, titles(["A", "B", "C"]), {
      now: 5000,
      own: new Set(["1"]),
    });
    assert.equal(burst.reason, "burst");
  });

  it("keeps only the colour wash under reduced motion", () => {
    const plan = motion.plan(before, titles(["A", "Two", "Three"]), { now: 5000, reduced: true });
    assert.equal(plan.mode, "reduced");
    assert.equal(plan.events[0].type, "title");
  });

  it("does not treat a card below an archive as a move", () => {
    const after = { cards: [before.cards[1], before.cards[2]] };
    const events = motion.diff(before, after).map((event) => event.type + ":" + event.taskId);
    assert.deepEqual(events, ["archive:1"]);
  });
});

describe("live move", () => {
  it("keeps the same card node on screen and flies a clone instead of replacing it", async () => {
    motion.resetForTests();
    const current = board([
      { id: "a", cards: [card("1", "One")] },
      { id: "b", cards: [card("2", "Two")] },
    ]);
    const next = board([
      { id: "a", cards: [] },
      { id: "b", cards: [card("1", "One"), card("2", "Two")] },
    ]);
    const moved = article(current.content, "1");
    const pending = motion.apply(current.content, next.content, ctx(current.doc, { now: 5000 }));

    assert.equal(moved.isConnected, true);
    assert.equal(moved.style.visibility, "hidden");
    assert.equal(ancestor(moved, (node) => node.hasAttribute("data-column")).dataset.column, "b");
    const clones = current.doc.querySelectorAll("[data-motion-clone]");
    assert.equal(clones.length, 1);
    assert.equal(clones[0].style.position, "fixed");
    assert.equal(clones[0].parentNode, current.doc.body);
    assert.equal(current.doc.querySelectorAll('[data-task="1"]').length, 1);
    const spacer = current.doc.querySelector("[data-motion-spacer]");
    assert.ok(spacer);
    assert.equal(anims(spacer)[0].options.easing, motion.EASE.move);
    assert.equal(anims(spacer)[0].options.duration, motion.travelDuration(COLUMN_PITCH));
    assert.equal(anims(moved.parentNode)[0].options.duration, motion.travelDuration(COLUMN_PITCH));
    assert.equal(anims(clones[0])[0].options.easing, motion.EASE.move);

    await drain(pending, current.doc);

    assert.equal(moved.isConnected, true);
    assert.equal(moved.style.visibility, "");
    assert.equal(current.doc.querySelectorAll("[data-motion-clone]").length, 0);
    assert.equal(current.doc.querySelectorAll("[data-motion-spacer]").length, 0);
    assert.equal(anims(moved).some((anim) => anim.options.duration === motion.DUR.land), true);
    assert.equal(
      anims(moved).find((anim) => anim.options.duration === motion.DUR.land).options.easing,
      motion.EASE.enter,
    );
    assert.equal(current.doc.getElementById("count-a").textContent, "0");
    assert.equal(anims(current.doc.getElementById("count-a"))[0].options.duration, motion.DUR.count);
    assert.equal(current.doc.body.scrollLeft || 0, 0);
    assert.equal(current.doc.body.scrollTop || 0, 0);
  });

  it("only lands when an end is off screen", async () => {
    motion.resetForTests();
    const current = board(
      [
        { id: "a", cards: [card("1", "One")] },
        { id: "b", cards: [] },
      ],
      { viewWidth: 280 },
    );
    const next = board(
      [
        { id: "a", cards: [] },
        { id: "b", cards: [card("1", "One")] },
      ],
      { viewWidth: 280 },
    );
    const moved = article(current.content, "1");
    const pending = motion.apply(current.content, next.content, ctx(current.doc, { now: 5000 }));

    assert.equal(moved.style.visibility, "");
    assert.equal(current.doc.querySelectorAll("[data-motion-clone]").length, 0);
    assert.equal(ancestor(moved, (node) => node.hasAttribute("data-column")).dataset.column, "b");
    assert.equal(anims(moved)[0].options.duration, motion.DUR.land);

    await drain(pending, current.doc);
    assert.equal(moved.isConnected, true);
  });
});

describe("reduced motion and quiet applies", () => {
  it("washes a moved card and does not travel, pop, type or pulse", async () => {
    motion.resetForTests();
    const current = board([
      { id: "a", cards: [card("1", "One", { agents: [{ id: "agent:7", signal: "" }] })] },
      { id: "b", cards: [] },
    ]);
    const next = board([
      { id: "a", cards: [] },
      { id: "b", cards: [card("1", "One", { agents: [{ id: "agent:7", signal: "" }] })] },
    ]);
    const moved = article(current.content, "1");
    const pending = motion.apply(
      current.content,
      next.content,
      ctx(current.doc, { now: 5000, reduced: true }),
    );

    assert.equal(current.doc.querySelectorAll("[data-motion-clone]").length, 0);
    assert.equal(current.doc.querySelectorAll(".board-motion-lap").length, 0);
    assert.equal(moved.style.visibility, "");
    const frames = anims(moved).flatMap((anim) => anim.keyframes);
    assert.ok(frames.length > 0);
    assert.equal(JSON.stringify(frames).includes("scale"), false);
    assert.equal(JSON.stringify(frames).includes("translate"), false);
    assert.equal(anims(current.doc.getElementById("count-b")).length, 0);
    await drain(pending, current.doc);
  });

  it("does not animate the first paint, a reconnect, a hidden tab or a burst", async () => {
    motion.resetForTests();
    motion.boot(0);
    const first = board([{ id: "a", cards: [card("1", "One")] }]);
    const renamed = board([{ id: "a", cards: [card("1", "Two")] }]);
    const early = motion.apply(first.content, renamed.content, ctx(first.doc, { now: 100 }));
    assert.equal(article(first.content, "1").querySelector("[data-task-link]").textContent, "Two");
    assert.equal(anims(article(first.content, "1")).length, 0);
    await drain(early, first.doc);

    motion.resetForTests();
    motion.noteReconnect(0);
    const late = board([{ id: "a", cards: [card("1", "One")] }]);
    const later = board([{ id: "a", cards: [card("1", "Two")] }]);
    const reconnect = motion.apply(late.content, later.content, ctx(late.doc, { now: 5000 }));
    assert.equal(anims(article(late.content, "1")).length, 0);
    await drain(reconnect, late.doc);

    motion.resetForTests();
    const hiddenNow = board([{ id: "a", cards: [card("1", "One")] }]);
    const hiddenNext = board([{ id: "a", cards: [card("1", "Two")] }]);
    await drain(
      motion.apply(hiddenNow.content, hiddenNext.content, ctx(hiddenNow.doc, { now: 5000, hidden: true })),
      hiddenNow.doc,
    );
    assert.equal(anims(article(hiddenNow.content, "1")).length, 0);

    motion.resetForTests();
    const burstNow = board([
      { id: "a", cards: [card("1", "One"), card("2", "Two"), card("3", "Three")] },
    ]);
    const burstNext = board([
      { id: "a", cards: [card("1", "A"), card("2", "B"), card("3", "C")] },
    ]);
    const originals = ["1", "2", "3"].map((id) => article(burstNow.content, id));
    await drain(
      motion.apply(burstNow.content, burstNext.content, ctx(burstNow.doc, { now: 5000 })),
      burstNow.doc,
    );
    for (const node of originals) {
      assert.equal(node.isConnected, true);
      assert.equal(anims(node).length, 0);
    }
  });
});

describe("content motions", () => {
  it("updates the accessible name immediately and lays the whole title out while typing", async () => {
    motion.resetForTests();
    const frames = [];
    const current = board([{ id: "a", cards: [card("1", "Old")] }]);
    const next = board([{ id: "a", cards: [card("1", "Newer")] }]);
    const link = article(current.content, "1").querySelector("[data-task-link]");
    const pending = motion.apply(
      current.content,
      next.content,
      ctx(current.doc, {
        now: 5000,
        trace(event) {
          if (event.type === "title-start" || event.type === "title-frame") frames.push(event);
        },
      }),
    );
    assert.equal(link.getAttribute("aria-label"), "Newer");
    assert.equal(frames[0].text, "Old");
    await drain(pending, current.doc);
    assert.ok(frames.some((event) => event.type === "title-frame"));
    for (const event of frames.filter((event) => event.type === "title-frame")) {
      assert.equal(event.laidOut, "Newer");
    }
    assert.equal(link.textContent, "Newer");
    assert.equal(link.hasAttribute("aria-label"), false);
  });

  it("shows the title while it types in (K195: the fade-out must not keep it hidden)", async () => {
    motion.resetForTests();
    const painted = [];
    const current = board([{ id: "a", cards: [card("1", "Old")] }]);
    const next = board([{ id: "a", cards: [card("1", "Newer")] }]);
    const link = article(current.content, "1").querySelector("[data-task-link]");
    const pending = motion.apply(
      current.content,
      next.content,
      ctx(current.doc, {
        now: 5000,
        trace(event) {
          if (event.type === "title-frame") painted.push(paintedOpacity(link));
        },
      }),
    );
    await drain(pending, current.doc);
    assert.equal(painted.length, [..."Newer"].length);
    assert.deepEqual(painted, painted.map(() => 1));
    assert.equal(paintedOpacity(link), 1);
  });

  it("laps only the agent who started working and removes the ring", async () => {
    motion.resetForTests();
    const agents = [
      { id: "agent:1", signal: "" },
      { id: "agent:2", signal: "" },
    ];
    const current = board([{ id: "a", cards: [card("1", "One", { agents })] }]);
    const next = board([
      {
        id: "a",
        cards: [
          card("1", "One", {
            agents: [
              { id: "agent:1", signal: "" },
              { id: "agent:2", signal: "working" },
            ],
          }),
        ],
      },
    ]);
    const cardNode = article(current.content, "1");
    const pending = motion.apply(current.content, next.content, ctx(current.doc, { now: 5000 }));
    const lap = cardNode.querySelector(".board-motion-lap");
    assert.ok(lap);
    assert.equal(cardNode.querySelectorAll(".board-motion-lap").length, 1);
    const quiet = cardNode.querySelector('[data-assignee="agent:1"]');
    const working = cardNode.querySelector('[data-assignee="agent:2"]');
    assert.equal(anims(quiet).length, 0);
    assert.equal(working.querySelector(".avatar-signal").classList.contains("motion-hold"), true);
    const path = lap.querySelector("path");
    assert.equal(anims(path)[0].options.duration, motion.DUR.trace);
    assert.equal(anims(path)[0].options.easing, motion.EASE.trace);
    await drain(pending, current.doc);
    assert.equal(cardNode.querySelectorAll(".board-motion-lap").length, 0);
    assert.equal(working.querySelector(".avatar-signal").classList.contains("motion-hold"), false);
  });

  it("pops an agent in and shrinks one out", async () => {
    motion.resetForTests();
    const current = board([
      { id: "a", cards: [card("1", "One", { agents: [{ id: "agent:1", signal: "" }] })] },
    ]);
    const leaving = board([{ id: "a", cards: [card("1", "One", { agents: [] })] }]);
    const node = article(current.content, "1");
    const leave = motion.apply(current.content, leaving.content, ctx(current.doc, { now: 5000 }));
    const ghost = node.querySelector("[data-motion-ghost]");
    assert.ok(ghost);
    assert.equal(anims(ghost)[0].options.duration, motion.DUR.avatarOut);
    assert.equal(anims(ghost)[0].options.easing, motion.EASE.exit);
    await drain(leave, current.doc);
    assert.equal(node.querySelectorAll("[data-motion-ghost]").length, 0);

    motion.resetForTests();
    const again = board([{ id: "a", cards: [card("1", "One", { agents: [] })] }]);
    const joined = board([
      { id: "a", cards: [card("1", "One", { agents: [{ id: "agent:9", signal: "" }] })] },
    ]);
    const enter = motion.apply(again.content, joined.content, ctx(again.doc, { now: 5000 }));
    const avatar = article(again.content, "1").querySelector('[data-assignee="agent:9"]');
    assert.equal(anims(avatar)[0].options.duration, motion.DUR.avatarIn);
    assert.equal(anims(avatar)[0].options.easing, motion.EASE.pop);
    await drain(enter, again.doc);
  });

  it("washes a comment without blocking and pops a changed column count", async () => {
    motion.resetForTests();
    const current = board([{ id: "a", cards: [card("1", "One", { activity: "1" })] }]);
    const next = board([{ id: "a", cards: [card("1", "One", { activity: "2" })] }]);
    const node = article(current.content, "1");
    const pending = motion.apply(current.content, next.content, ctx(current.doc, { now: 5000 }));
    assert.equal(anims(node)[0].options.duration, motion.DUR.wash);
    assert.equal(anims(node)[0].options.easing, motion.EASE.exit);
    await drain(pending, current.doc);

    motion.resetForTests();
    const from = board([
      { id: "a", cards: [card("1", "One")] },
      { id: "b", cards: [] },
    ]);
    const to = board([
      { id: "a", cards: [] },
      { id: "b", cards: [card("1", "One")] },
    ]);
    const move = motion.apply(from.content, to.content, ctx(from.doc, { now: 5000 }));
    assert.equal(anims(from.doc.getElementById("count-a"))[0].options.duration, 220);
    assert.equal(anims(from.doc.getElementById("count-a"))[0].options.easing, motion.EASE.enter);
    await drain(move, from.doc);
  });

  it("enters a created card and exits an archived one", async () => {
    motion.resetForTests();
    const current = board([{ id: "a", cards: [card("1", "One")] }]);
    const created = board([{ id: "a", cards: [card("1", "One"), card("2", "New")] }]);
    const create = motion.apply(current.content, created.content, ctx(current.doc, { now: 5000 }));
    const createdCard = article(current.content, "2");
    const createdItem = createdCard.parentNode;
    assert.equal(anims(createdItem)[0].options.duration, motion.DUR.createGrow);
    assert.equal(anims(createdCard)[0].options.duration, motion.DUR.createIn);
    assert.equal(anims(createdCard)[0].options.delay, motion.DUR.createDelay);
    assert.equal(motion.DUR.createIn + motion.DUR.createDelay, 260);
    await drain(create, current.doc);
    assert.equal(createdItem.style.height, "");

    motion.resetForTests();
    const alive = board([{ id: "a", cards: [card("1", "One"), card("2", "Two")] }]);
    const archived = board([{ id: "a", cards: [card("1", "One")] }]);
    const gone = article(alive.content, "2");
    const exit = motion.apply(alive.content, archived.content, ctx(alive.doc, { now: 5000 }));
    assert.equal(anims(gone)[0].options.duration, motion.DUR.archiveOut);
    assert.equal(anims(gone)[0].options.easing, motion.EASE.exit);
    assert.equal(anims(gone.parentNode)[0].options.duration, motion.DUR.archiveCollapse);
    assert.equal(anims(gone.parentNode)[0].options.delay, motion.DUR.archiveOut - 60);
    assert.equal(motion.DUR.archiveOut - 60 + motion.DUR.archiveCollapse, 300);
    await drain(exit, alive.doc);
    assert.equal(gone.isConnected, false);
    assert.equal(article(alive.content, "1").isConnected, true);
  });
});

describe("interruptions", () => {
  it("settles a card that is still moving before playing the next event", async () => {
    motion.resetForTests();
    const current = board([
      { id: "a", cards: [card("1", "One")] },
      { id: "b", cards: [] },
    ]);
    const moved = board([
      { id: "a", cards: [] },
      { id: "b", cards: [card("1", "One")] },
    ]);
    const renamed = board([
      { id: "a", cards: [] },
      { id: "b", cards: [card("1", "Two")] },
    ]);
    const node = article(current.content, "1");
    const first = motion.apply(current.content, moved.content, ctx(current.doc, { now: 5000 }));
    assert.equal(current.doc.querySelectorAll("[data-motion-clone]").length, 1);
    assert.equal(node.style.visibility, "hidden");
    const second = motion.apply(current.content, renamed.content, ctx(current.doc, { now: 5200 }));
    assert.equal(current.doc.querySelectorAll("[data-motion-clone]").length, 0);
    assert.equal(current.doc.querySelectorAll("[data-motion-spacer]").length, 0);
    assert.equal(node.style.visibility, "");
    assert.equal(node.isConnected, true);
    assert.equal(node.querySelector("[data-task-link]").getAttribute("aria-label"), "Two");
    await drain(Promise.all([first, second]), current.doc);
    assert.equal(node.querySelector("[data-task-link]").textContent, "Two");
    assert.equal(current.doc.querySelectorAll("[data-motion-clone]").length, 0);
  });

  it("does not type a labels-only change, and keeps the screen-reader label span", async () => {
    motion.resetForTests();
    const frames = [];
    const current = board([{ id: "a", cards: [card("1", "One")] }]);
    const next = board([{ id: "a", cards: [card("1", "One", { labels: "Bug" })] }]);
    const pending = motion.apply(
      current.content,
      next.content,
      ctx(current.doc, {
        now: 5000,
        trace(event) {
          if (event.type === "title-start" || event.type === "title-frame") frames.push(event);
        },
      }),
    );
    await drain(pending, current.doc);
    const link = article(current.content, "1").querySelector("[data-task-link]");
    const hidden = link.querySelector(".sr-only");
    assert.equal(frames.length, 0);
    assert.ok(hidden);
    assert.match(hidden.textContent, /Labels: Bug/);
    assert.equal(
      [...link.childNodes].some((node) => node.nodeType === 3 && node.textContent.includes("Labels")),
      false,
    );
    assert.equal(
      [...link.childNodes].filter((node) => node.nodeType === 3).map((node) => node.textContent).join(""),
      "One",
    );
  });

  it("restores the screen-reader label span after a title types in", async () => {
    motion.resetForTests();
    const frames = [];
    const current = board([{ id: "a", cards: [card("1", "One", { labels: "Bug" })] }]);
    const next = board([{ id: "a", cards: [card("1", "Two", { labels: "Bug" })] }]);
    const pending = motion.apply(
      current.content,
      next.content,
      ctx(current.doc, {
        now: 5000,
        trace(event) {
          if (event.type === "title-frame") frames.push(event);
        },
      }),
    );
    await drain(pending, current.doc);
    const link = article(current.content, "1").querySelector("[data-task-link]");
    const hidden = link.querySelector(".sr-only");
    assert.ok(frames.length > 0);
    for (const event of frames) assert.equal(event.laidOut, "Two");
    assert.ok(hidden);
    assert.match(hidden.textContent, /Labels: Bug/);
    assert.equal(
      [...link.childNodes].filter((node) => node.nodeType === 3).map((node) => node.textContent).join(""),
      "Two",
    );
  });

  it("does not fly a card the viewer just moved", async () => {
    motion.resetForTests();
    const current = board([
      { id: "a", cards: [card("1", "One")] },
      { id: "b", cards: [] },
    ]);
    const next = board([
      { id: "a", cards: [] },
      { id: "b", cards: [card("1", "One")] },
    ]);
    const node = article(current.content, "1");
    const pending = motion.apply(
      current.content,
      next.content,
      ctx(current.doc, { now: 5000, own: new Set(["1"]) }),
    );
    assert.equal(node.style.visibility, "");
    assert.equal(current.doc.querySelectorAll("[data-motion-clone]").length, 0);
    assert.equal(ancestor(node, (el) => el.hasAttribute("data-column")).dataset.column, "b");
    await drain(pending, current.doc);
    assert.equal(node.isConnected, true);
  });
});

function htmxSpy() {
  const calls = [];
  return {
    calls,
    process(node) {
      calls.push(["process", node]);
    },
    trigger(node, name) {
      calls.push(["trigger", name, node]);
    },
  };
}

describe("htmx after a live apply", () => {
  it("processes the morphed board on an instant apply and a reduced-motion apply before htmx:load", async () => {
    motion.resetForTests();
    const current = board([{ id: "a", cards: [card("1", "One")] }]);
    const next = board([{ id: "a", cards: [card("1", "One")] }]);
    const form = next.doc.createElement("form");
    form.id = "add-task";
    form.setAttribute("hx-post", "/c/1/tasks/");
    next.content.querySelector('[data-column="a"]').append(form);
    const spy = htmxSpy();
    current.doc.defaultView.htmx = spy;
    const instant = motion.apply(current.content, next.content, ctx(current.doc, { now: 5000 }));
    const processed = spy.calls.filter((call) => call[0] === "process").map((call) => call[1]);
    const loadAt = spy.calls.findIndex((call) => call[0] === "trigger");
    const processAt = spy.calls.findIndex((call) => call[0] === "process" && call[1] === current.content);
    assert.ok(processAt >= 0 && processAt < loadAt);
    assert.ok(processed.includes(current.content));
    assert.equal(current.content.querySelector("[hx-post]").getAttribute("hx-post"), "/c/1/tasks/");
    await drain(instant, current.doc);

    motion.resetForTests();
    const reducedNow = board([{ id: "a", cards: [card("1", "One")] }]);
    const reducedNext = board([{ id: "a", cards: [card("1", "Two")] }]);
    const reducedForm = reducedNext.doc.createElement("form");
    reducedForm.setAttribute("hx-get", "/t/1/");
    reducedNext.content.querySelector('[data-column="a"]').append(reducedForm);
    const reducedSpy = htmxSpy();
    reducedNow.doc.defaultView.htmx = reducedSpy;
    const reduced = motion.apply(
      reducedNow.content,
      reducedNext.content,
      ctx(reducedNow.doc, { now: 5000, reduced: true }),
    );
    assert.ok(reducedSpy.calls.some((call) => call[0] === "process" && call[1] === reducedNow.content));
    assert.equal(reducedNow.content.querySelector("[hx-get]").getAttribute("hx-get"), "/t/1/");
    const reducedProcess = reducedSpy.calls.findIndex((call) => call[0] === "process");
    const reducedLoad = reducedSpy.calls.findIndex((call) => call[0] === "trigger");
    assert.ok(reducedProcess >= 0 && reducedProcess < reducedLoad);
    await drain(reduced, reducedNow.doc);
  });

  it("processes out-of-band nodes from a live html apply", async () => {
    motion.resetForTests();
    const current = board([{ id: "a", cards: [card("1", "One")] }]);
    const previous = current.doc.createElement("details");
    previous.id = "add-column";
    current.doc.body.append(previous);
    const parsed = board([{ id: "a", cards: [card("1", "One")] }]);
    const oob = parsed.doc.createElement("details");
    oob.id = "add-column";
    oob.setAttribute("hx-swap-oob", "true");
    const form = parsed.doc.createElement("form");
    form.setAttribute("hx-post", "/b/1/columns/");
    oob.append(form);
    parsed.doc.body.append(oob);
    const spy = htmxSpy();
    current.doc.defaultView.htmx = spy;
    const previousParser = global.DOMParser;
    global.DOMParser = class {
      parseFromString() {
        return parsed.doc;
      }
    };
    try {
      const pending = motion.applyHtml(current.content, "<div></div>", ctx(current.doc, { now: 5000 }));
      const add = current.doc.getElementById("add-column");
      assert.notEqual(add, previous);
      assert.equal(add.querySelector("[hx-post]").getAttribute("hx-post"), "/b/1/columns/");
      assert.ok(spy.calls.some((call) => call[0] === "process" && call[1] === current.content));
      assert.ok(spy.calls.some((call) => call[0] === "process" && call[1] === add));
      const lastProcess = spy.calls.findLastIndex((call) => call[0] === "process");
      const loadAt = spy.calls.findIndex((call) => call[0] === "trigger");
      assert.ok(lastProcess < loadAt);
      await drain(pending, current.doc);
    } finally {
      global.DOMParser = previousParser;
    }
  });
});

describe("waiting on you (K162, option A: amber settle)", () => {
  const ask = { id: "9", question: "Ship it?" };

  it("reads a card that starts waiting, stops waiting or is asked again", () => {
    const plain = { cards: [{ id: "1", column: "a", title: "One", agents: [], extra: "x", wait: null }] };
    const waiting = { cards: [{ ...plain.cards[0], extra: "y", wait: "Ship it?" }] };
    const reasked = { cards: [{ ...plain.cards[0], extra: "z", wait: "Ship it now?" }] };
    assert.deepEqual(motion.diff(plain, waiting), [{ type: "wait", taskId: "1", on: true }]);
    assert.deepEqual(motion.diff(waiting, plain), [{ type: "wait", taskId: "1", on: false }]);
    assert.deepEqual(motion.diff(waiting, reasked), [{ type: "reask", taskId: "1" }]);
  });

  it("eases the card into its amber ring, opens the box and pops the count, with no wash", async () => {
    motion.resetForTests();
    const current = board([{ id: "a", cards: [card("1", "One")] }]);
    const next = board([{ id: "a", cards: [card("1", "One", { wait: ask })] }]);
    const count = pill(current.doc, 1);
    const node = article(current.content, "1");
    const pending = motion.apply(
      current.content,
      next.content,
      ctx(current.doc, { now: 5000, pillBefore: { here: 0, elsewhere: 0 } }),
    );
    const settle = anims(node).find((anim) => anim.options.duration === motion.DUR.waitSettle);
    assert.ok(settle, "the card settles into amber");
    assert.equal(motion.DUR.waitSettle, 900);
    assert.equal(settle.options.easing, motion.EASE.enter);
    const frames = shadows(settle);
    assert.match(frames[0], /inset 0 0 0 999px var\(--surface\)/);
    assert.match(frames[1], /0 0 0 6px/);
    assert.equal(settle.keyframes[1].offset, motion.DUR.waitFade / motion.DUR.waitSettle);
    assert.equal(motion.DUR.waitFade, 240);
    assert.match(frames[2], /0 0 0 3px color-mix\(in srgb, var\(--wait-border\) 25%, transparent\)/);
    assert.ok(!anims(node).some((anim) => anim.options.duration === motion.DUR.wash), "no violet wash");
    const box = node.querySelector("[data-waitbox]");
    assert.equal(anims(box)[0].options.duration, motion.DUR.boxOpen);
    assert.equal(motion.DUR.boxOpen, 220);
    assert.deepEqual(anims(box)[0].keyframes, [
      { height: "0px", paddingTop: "0px", paddingBottom: "0px", marginTop: "0px", opacity: 0 },
      { height: "96px", opacity: 1 },
    ]);
    assert.equal(anims(count)[0].options.duration, motion.DUR.count);
    await drain(pending, current.doc);
    assert.equal(box.style.height, "");
    assert.equal(box.style.overflow, "");
  });

  it("fades the box and the amber out when someone else answers, and moves focus to the title", async () => {
    motion.resetForTests();
    const current = board([{ id: "a", cards: [card("1", "One", { wait: ask })] }]);
    const next = board([{ id: "a", cards: [card("1", "One")] }]);
    const count = pill(current.doc, 0);
    const node = article(current.content, "1");
    node.querySelector("[data-live-key]").focus();
    const pending = motion.apply(
      current.content,
      next.content,
      ctx(current.doc, { now: 5000, pillBefore: { here: 1, elsewhere: 0 }, focusKey: '[data-live-key="approve-9"]' }),
    );
    const ghost = node.querySelector("[data-motion-ghost]");
    assert.ok(ghost, "the old box stays on screen while it collapses");
    assert.equal(ghost.getAttribute("aria-hidden"), "true");
    const fade = anims(ghost).find((anim) => anim.options.duration === motion.DUR.boxFade);
    const collapse = anims(ghost).find((anim) => anim.options.duration === motion.DUR.boxCollapse);
    assert.ok(fade && collapse);
    assert.equal(motion.DUR.boxFade, 160);
    assert.equal(motion.DUR.boxCollapse, 300);
    const amber = anims(node).find((anim) => anim.options.duration === motion.DUR.waitFade);
    assert.ok(amber, "the amber fades out");
    assert.match(shadows(amber)[0], /0 0 0 3px/);
    // K161 rev 2: this board going to 0 cools the pill back to neutral, no pop.
    assert.equal(anims(count).length, 1);
    assert.equal(anims(count)[0].options.duration, motion.DUR.pillCool);
    assert.equal(anims(count)[0].options.easing, motion.EASE.exit);
    assert.equal(current.doc.activeElement, node.querySelector("[data-task-link]"));
    await drain(pending, current.doc);
    assert.equal(node.querySelector("[data-motion-ghost]"), null);
    assert.equal(current.doc.activeElement, node.querySelector("[data-task-link]"));
  });

  it("only fades in the new question on a re-ask", async () => {
    motion.resetForTests();
    const current = board([{ id: "a", cards: [card("1", "One", { wait: ask })] }]);
    const next = board([{ id: "a", cards: [card("1", "One", { wait: { id: "10", question: "Now?" } })] }]);
    const node = article(current.content, "1");
    const pending = motion.apply(current.content, next.content, ctx(current.doc, { now: 5000 }));
    const question = node.querySelector("[data-wait-question]");
    assert.equal(question.textContent, "Now?");
    assert.deepEqual(anims(question)[0].keyframes, [{ opacity: 0 }, { opacity: 1 }]);
    assert.deepEqual(anims(node), []);
    await drain(pending, current.doc);
  });

  it("is instant under reduced motion, quiet windows and bursts, count included", async () => {
    const cases = [
      { reduced: true, now: 5000 },
      { hidden: true, now: 5000 },
      { now: 100, boot: 0 },
    ];
    for (const extra of cases) {
      motion.resetForTests();
      if (extra.boot !== undefined) motion.boot(extra.boot);
      const current = board([{ id: "a", cards: [card("1", "One")] }]);
      const next = board([{ id: "a", cards: [card("1", "One", { wait: ask })] }]);
      const count = pill(current.doc, 1);
      const node = article(current.content, "1");
      const pending = motion.apply(
        current.content,
        next.content,
        ctx(current.doc, { ...extra, pillBefore: { here: 0, elsewhere: 0 } }),
      );
      assert.deepEqual(anims(node), [], JSON.stringify(extra));
      assert.deepEqual(anims(node.querySelector("[data-waitbox]")), [], JSON.stringify(extra));
      assert.deepEqual(anims(count), [], JSON.stringify(extra));
      await drain(pending, current.doc);
    }

    motion.resetForTests();
    const many = board([{ id: "a", cards: [card("1", "One"), card("2", "Two"), card("3", "Three")] }]);
    const asked = board([
      { id: "a", cards: [card("1", "One", { wait: ask }), card("2", "Two", { wait: ask }), card("3", "Three", { wait: ask })] },
    ]);
    const count = pill(many.doc, 3);
    const burst = motion.apply(many.content, asked.content, ctx(many.doc, { now: 5000, pillBefore: { here: 0, elsewhere: 0 } }));
    assert.deepEqual(anims(article(many.content, "1")), []);
    assert.deepEqual(anims(count), []);
    await drain(burst, many.doc);
  });

  it("pops only the count when the card is off screen or on another board", async () => {
    motion.resetForTests();
    const current = board(
      [
        { id: "a", cards: [] },
        { id: "b", cards: [card("1", "One")] },
      ],
      { viewWidth: 200 },
    );
    const next = board([
      { id: "a", cards: [] },
      { id: "b", cards: [card("1", "One", { wait: ask })] },
    ]);
    const count = pill(current.doc, 1);
    const node = article(current.content, "1");
    const pending = motion.apply(current.content, next.content, ctx(current.doc, { now: 5000, pillBefore: { here: 0, elsewhere: 0 } }));
    assert.deepEqual(anims(node), []);
    assert.equal(anims(count).length, 1);
    await drain(pending, current.doc);

    motion.resetForTests();
    const elsewhere = board([{ id: "a", cards: [card("1", "One")] }]);
    const same = board([{ id: "a", cards: [card("1", "One")] }]);
    const other = pill(elsewhere.doc, 2);
    const quiet = motion.apply(elsewhere.content, same.content, ctx(elsewhere.doc, { now: 5000, pillBefore: { here: 1, elsewhere: 0 } }));
    assert.equal(anims(other).length, 1);
    await drain(quiet, elsewhere.doc);
  });

  it("does not pop the count for the viewer's own answer", async () => {
    motion.resetForTests();
    const current = board([{ id: "a", cards: [card("1", "One", { wait: ask })] }]);
    const next = board([{ id: "a", cards: [card("1", "One")] }]);
    const count = pill(current.doc, 0);
    const pending = motion.apply(
      current.content,
      next.content,
      ctx(current.doc, { now: 5000, pillBefore: { here: 1, elsewhere: 0 }, own: new Set(["1"]) }),
    );
    assert.deepEqual(anims(article(current.content, "1")), []);
    assert.deepEqual(anims(count), []);
    await drain(pending, current.doc);
  });

  it("reads the count before the out-of-band swap of a live html apply", async () => {
    motion.resetForTests();
    const current = board([{ id: "a", cards: [card("1", "One")] }]);
    pill(current.doc, 0);
    const parsed = board([{ id: "a", cards: [card("1", "One")] }]);
    const fresh = pill(parsed.doc, 1);
    fresh.parentNode.setAttribute("hx-swap-oob", "true");
    const previousParser = global.DOMParser;
    global.DOMParser = class {
      parseFromString() {
        return parsed.doc;
      }
    };
    try {
      const pending = motion.applyHtml(current.content, "<div></div>", ctx(current.doc, { now: 5000 }));
      const live = current.doc.getElementById("waiting-pill").querySelector("b");
      assert.equal(live.textContent, "1");
      assert.equal(anims(live).length, 1);
      await drain(pending, current.doc);
    } finally {
      global.DOMParser = previousParser;
    }
  });
});

// The top bar's Waiting pill (K161): amber is this board only, the other
// boards a gray +N. It arrives out of band with the board's /live answer.
function waitingPill(doc, here, elsewhere, oob) {
  const pill = doc.createElement("span");
  pill.id = "waiting-pill";
  pill.setAttribute("data-here", String(here));
  pill.setAttribute("data-elsewhere", String(elsewhere));
  if (oob) pill.setAttribute("hx-swap-oob", "true");
  if (here) {
    const count = doc.createElement("b");
    count.setAttribute("data-waiting-here", "");
    count.textContent = String(here);
    pill.append(count);
  }
  if (elsewhere) {
    const others = doc.createElement("b");
    others.setAttribute("data-waiting-elsewhere", "");
    others.textContent = "+" + elsewhere;
    pill.append(others);
  }
  doc.body.append(pill);
  return pill;
}

async function applyPill(before, after, extra = {}) {
  const current = board([{ id: "a", cards: [card("1", "One")] }]);
  waitingPill(current.doc, ...before, false);
  const parsed = board([{ id: "a", cards: [card("1", "One")] }]);
  waitingPill(parsed.doc, ...after, true);
  const previousParser = global.DOMParser;
  global.DOMParser = class {
    parseFromString() {
      return parsed.doc;
    }
  };
  try {
    const pending = motion.applyHtml(current.content, "", ctx(current.doc, { now: 5000, ...extra }));
    const pill = current.doc.getElementById("waiting-pill");
    await drain(pending, current.doc);
    return {
      pill: anims(pill),
      here: anims(pill.querySelector("[data-waiting-here]")),
      elsewhere: anims(pill.querySelector("[data-waiting-elsewhere]")),
    };
  } finally {
    global.DOMParser = previousParser;
  }
}

describe("dependency chip (K212.3, K288)", () => {
  it("washes a card whose chip leaves once its dependencies are done", async () => {
    motion.resetForTests();
    const current = board([{ id: "a", cards: [card("1", "One", { dep: "blocked" })] }]);
    const next = board([{ id: "a", cards: [card("1", "One")] }]);
    const node = article(current.content, "1");
    assert.ok(node.querySelector("[data-dependency-chip]"));
    const pending = motion.apply(current.content, next.content, ctx(current.doc, { now: 5000 }));
    assert.equal(node.querySelector("[data-dependency-chip]"), null);
    assert.ok(anims(node).some((anim) => anim.options.duration === motion.DUR.wash), "wash");
    await drain(pending, current.doc);
  });
});

describe("field chips (K257.4)", () => {
  const base = { id: "1", column: "a", title: "One", agents: [], extra: "x" };

  it("reads the chips that are new or changed, and not a wash for them", () => {
    const before = { cards: [{ ...base, chips: { deadline: ":Nov 28", risk: "Low" } }] };
    const after = { cards: [{ ...base, extra: "y", chips: { deadline: "soon:Nov 21", risk: "Low", pr: ":PR #7" } }] };
    assert.deepEqual(motion.diff(before, after), [{ type: "chip", taskId: "1", keys: ["deadline", "pr"] }]);
  });

  it("washes a card whose chip went away: nothing is left to pop", () => {
    const before = { cards: [{ ...base, chips: { risk: "Low" } }] };
    const after = { cards: [{ ...base, extra: "y", chips: {} }] };
    assert.deepEqual(motion.diff(before, after), [{ type: "update", taskId: "1" }]);
  });

  it("pops only the changed chip in 320 ms on the enter curve, with no wash", async () => {
    motion.resetForTests();
    const current = board([{ id: "a", cards: [card("1", "One", { chips: { deadline: ":Nov 28", risk: "Low" } })] }]);
    const next = board([{ id: "a", cards: [card("1", "One", { chips: { deadline: "soon:Nov 21", risk: "Low" } })] }]);
    const node = article(current.content, "1");
    const pending = motion.apply(current.content, next.content, ctx(current.doc, { now: 5000 }));
    const deadline = node.querySelector('[data-field-chip="deadline"]');
    assert.equal(deadline.getAttribute("data-field-chip-value"), "soon:Nov 21");
    const [pop] = anims(deadline);
    assert.equal(motion.DUR.fieldChip, 320);
    assert.deepEqual(pop.keyframes, [
      { transform: "scale(.85)", opacity: 0.3 },
      { transform: "scale(1)", opacity: 1 },
    ]);
    assert.deepEqual(pop.options, { duration: 320, easing: "cubic-bezier(.2,.8,.2,1)" });
    assert.equal(anims(node.querySelector('[data-field-chip="risk"]')).length, 0);
    assert.ok(!anims(node).some((anim) => anim.options.duration === motion.DUR.wash), "no wash");
    await drain(pending, current.doc);
  });

  it("changes at once with reduced motion", async () => {
    motion.resetForTests();
    const current = board([{ id: "a", cards: [card("1", "One", { chips: { risk: "Low" } })] }]);
    const next = board([{ id: "a", cards: [card("1", "One", { chips: { risk: "High" } })] }]);
    const node = article(current.content, "1");
    const pending = motion.apply(
      current.content,
      next.content,
      ctx(current.doc, { now: 5000, reduced: true }),
    );
    const risk = node.querySelector('[data-field-chip="risk"]');
    assert.equal(risk.getAttribute("data-field-chip-value"), "High");
    assert.equal(anims(risk).length, 0);
    assert.equal(anims(node).length, 0);
    await drain(pending, current.doc);
  });
});

describe("Waiting pill (K161)", () => {
  it("turns amber and pops the count when this board goes from 0 to N", async () => {
    motion.resetForTests();
    const played = await applyPill([0, 2], [1, 2]);
    assert.equal(played.pill.length, 1);
    assert.equal(played.pill[0].options.duration, 220);
    assert.equal(played.pill[0].options.easing, motion.EASE.enter);
    assert.equal(played.pill[0].keyframes[1].backgroundColor, "var(--wait-soft)");
    assert.equal(played.here.length, 1);
    assert.equal(played.here[0].options.duration, 220);
    assert.equal(played.here[0].options.easing, motion.EASE.pop);
    assert.equal(played.here[0].keyframes[0].transform, "scale(.6)");
    assert.equal(played.elsewhere.length, 0);
  });

  it("only swaps the gray digits when another board changes", async () => {
    motion.resetForTests();
    const played = await applyPill([0, 2], [0, 3]);
    assert.equal(played.pill.length, 0);
    assert.equal(played.elsewhere.length, 1);
    assert.equal(played.elsewhere[0].options.duration, 150);
    assert.equal(played.elsewhere[0].options.easing, motion.EASE.enter);
    assert.deepEqual(played.elsewhere[0].keyframes[0], { opacity: 0, transform: "translateY(2px)" });
  });

  it("goes back to neutral in 160 ms with no pop when this board empties", async () => {
    motion.resetForTests();
    const played = await applyPill([1, 2], [0, 2]);
    assert.equal(played.pill.length, 1);
    assert.equal(played.pill[0].options.duration, 160);
    assert.equal(played.pill[0].options.easing, motion.EASE.exit);
    assert.equal(played.pill[0].keyframes[1].backgroundColor, "var(--surface)");
    assert.equal(played.elsewhere.length, 0);
  });

  it("changes instantly under reduced motion, on first paint, after a reconnect and in a hidden tab", async () => {
    for (const setup of [
      () => ({ reduced: true }),
      () => (motion.boot(4900), {}),
      () => (motion.noteReconnect(0), {}),
      () => ({ hidden: true }),
    ]) {
      motion.resetForTests();
      const played = await applyPill([0, 2], [1, 3], setup());
      assert.deepEqual([played.pill.length, played.here.length, played.elsewhere.length], [0, 0, 0]);
    }
  });
});

// The top bar's @ button (K115.5, tasks/_mentions_button.html), swapped out
// of band like the pill: `count` new mentions, its badge only when above 0.
function mentionsButton(doc, count, oob) {
  const button = doc.createElement("span");
  button.id = "mentions-button";
  button.setAttribute("data-new", String(count));
  if (oob) button.setAttribute("hx-swap-oob", "true");
  if (count) {
    const badge = doc.createElement("b");
    badge.setAttribute("data-mentions-new", "");
    badge.textContent = String(count);
    button.append(badge);
  }
  doc.body.append(button);
}

async function applyMentions(before, after, extra = {}) {
  const current = board([{ id: "a", cards: [card("1", "One")] }]);
  mentionsButton(current.doc, before, false);
  const parsed = board([{ id: "a", cards: [card("1", "One")] }]);
  mentionsButton(parsed.doc, after, true);
  const previousParser = global.DOMParser;
  global.DOMParser = class {
    parseFromString() {
      return parsed.doc;
    }
  };
  try {
    const pending = motion.applyHtml(current.content, "", ctx(current.doc, { now: 5000, ...extra }));
    const badge = current.doc.getElementById("mentions-button").querySelector("[data-mentions-new]");
    await drain(pending, current.doc);
    return anims(badge);
  } finally {
    global.DOMParser = previousParser;
  }
}

describe("Mentions button (K115.5)", () => {
  it("pops the count for 250 ms when someone else mentions the viewer", async () => {
    for (const [before, after] of [
      [0, 1],
      [2, 3],
    ]) {
      motion.resetForTests();
      const played = await applyMentions(before, after);
      assert.equal(played.length, 1);
      assert.equal(played[0].options.duration, 250);
      assert.equal(played[0].options.easing, "cubic-bezier(.2,.8,.2,1)");
    }
  });

  it("stays still when the count does not grow", async () => {
    for (const [before, after] of [
      [2, 2],
      [3, 1],
    ]) {
      motion.resetForTests();
      assert.deepEqual(await applyMentions(before, after), []);
    }
  });

  it("changes instantly under reduced motion, on first paint, after a reconnect and in a hidden tab", async () => {
    for (const setup of [
      () => ({ reduced: true }),
      () => (motion.boot(4900), {}),
      () => (motion.noteReconnect(0), {}),
      () => ({ hidden: true }),
    ]) {
      motion.resetForTests();
      assert.deepEqual(await applyMentions(0, 1, setup()), []);
    }
  });
});

// The agents chip (K180, boards/agents_chip.js) arrives out of band too: the
// board's motion reads it before the swap and lets it move on the pill's
// terms.
describe("Agents chip (K180)", () => {
  async function applyWithChip(extra = {}) {
    const calls = [];
    const previous = globalThis.AgentsChip;
    globalThis.AgentsChip = {
      read: () => ({ state: "", visible: false }),
      afterSwap: (doc, before, animate) => calls.push({ before, animate }),
    };
    try {
      await applyPill([0, 0], [0, 0], extra);
    } finally {
      globalThis.AgentsChip = previous;
    }
    return calls;
  }

  it("asks the chip to play someone else's change, with what it was before", async () => {
    motion.resetForTests();
    const calls = await applyWithChip();
    assert.deepEqual(calls, [{ before: { state: "", visible: false }, animate: true }]);
  });

  it("keeps it still under reduced motion, on first paint, after a reconnect and in a hidden tab", async () => {
    for (const setup of [
      () => ({ reduced: true }),
      () => (motion.boot(4900), {}),
      () => (motion.noteReconnect(0), {}),
      () => ({ hidden: true }),
    ]) {
      motion.resetForTests();
      const calls = await applyWithChip(setup());
      assert.deepEqual(
        calls.map((call) => call.animate),
        [false],
      );
    }
  });
});
