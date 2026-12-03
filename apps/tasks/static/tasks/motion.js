// Live motion on the board (K159). The open board already re-renders from
// /live; this replays that swap as motion instead of letting the card blink
// out. No new server event: the before/after DOM is the event. live.js is
// the only caller, and only on the board page.
//
// A move keeps the real card node (it is hidden while a fixed clone flies),
// so the card never leaves the document. prefers-reduced-motion, the quiet
// window, a reconnect, a hidden tab, a burst and the viewer's own action
// all settle with no travel.
//
// A card that starts waiting on you (K162, option A) eases into its amber
// ring instead of washing violet, its wait box opens, and the top bar's
// count pops; answered by someone else, it fades back.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.BoardMotion = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const EASE = {
    enter: "cubic-bezier(.2,.8,.2,1)",
    exit: "cubic-bezier(.4,0,1,1)",
    move: "cubic-bezier(.45,0,.2,1)",
    pop: "cubic-bezier(.34,1.56,.64,1)",
    trace: "ease-in-out",
  };

  const DUR = {
    moveMin: 280,
    moveMax: 420,
    land: 180,
    trace: 450,
    dotIn: 220,
    dotDelay: 250,
    avatarIn: 300,
    avatarOut: 160,
    shift: 200,
    titleOut: 90,
    typeMax: 600,
    typeChar: 28,
    caret: 140,
    wash: 1200,
    count: 220,
    // The top bar's @ count (K115.5): Design's count-pop.
    mentionsPop: 250,
    createGrow: 220,
    createIn: 220,
    createDelay: 40,
    archiveOut: 160,
    archiveCollapse: 200,
    quiet: 600,
    burstCount: 3,
    burstWindow: 500,
    // Waiting on you (K162, option A: amber settle).
    waitFade: 240,
    waitSettle: 900,
    boxOpen: 220,
    boxFade: 160,
    boxCollapse: 300,
    reask: 220,
    // The top-bar pill per board (K161 rev 2).
    pillWarm: 220,
    pillCool: 160,
    pillSwap: 150,
    // A card field chip that changed (K257.4): Design's 320 ms pop.
    fieldChip: 320,
  };

  // The waiting card's resting ring (tasks/_card.html), and the events that
  // replace the generic wash for it.
  const WAIT_RING = "color-mix(in srgb, var(--wait-border) 25%, transparent)";
  const WAIT = new Set(["wait", "reask"]);

  const LAYOUT = new Set(["move", "create", "archive"]);

  let epoch = 0;
  let jobs = [];
  let layoutInflight = 0;
  const busyCount = new Map();
  let recent = [];
  let quietUntil = 0;
  let skipNext = false;

  function travelDuration(distance) {
    return Math.round(Math.min(DUR.moveMax, Math.max(DUR.moveMin, 260 + distance * 0.1)));
  }

  function typeTiming(text) {
    const length = [...String(text)].length;
    if (!length) return { fade: DUR.titleOut, per: 0, total: 0 };
    const per = Math.min(DUR.typeChar, DUR.typeMax / length);
    return { fade: DUR.titleOut, per, total: per * length };
  }

  function nowOf(ctx) {
    if (ctx.now != null) return ctx.now;
    return typeof performance !== "undefined" ? performance.now() : Date.now();
  }

  function sleep(ms, ctx) {
    if (typeof ctx.sleep === "function") return ctx.sleep(ms);
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  function trace(ctx, event) {
    if (typeof ctx.trace === "function") ctx.trace(event);
  }

  function boot(now) {
    quietUntil = (now == null ? nowOf({}) : now) + DUR.quiet;
  }

  function noteReconnect(now) {
    const stamp = now == null ? nowOf({}) : now;
    quietUntil = stamp + DUR.quiet;
    skipNext = true;
  }

  function resetForTests() {
    settle();
    epoch = 0;
    jobs = [];
    layoutInflight = 0;
    busyCount.clear();
    recent = [];
    quietUntil = 0;
    skipNext = false;
  }

  function busyAdd(id) {
    if (!id) return;
    busyCount.set(id, (busyCount.get(id) || 0) + 1);
  }

  function busyDel(id) {
    if (!id) return;
    const left = (busyCount.get(id) || 1) - 1;
    if (left <= 0) busyCount.delete(id);
    else busyCount.set(id, left);
  }

  function isBusy(id) {
    return busyCount.has(id);
  }

  function job(cleanup, options = {}) {
    const generation = epoch;
    const taskId = options.taskId || null;
    const layout = Boolean(options.layout);
    if (layout) layoutInflight += 1;
    busyAdd(taskId);
    const entry = {
      done: false,
      cleanup() {
        if (entry.done) return;
        entry.done = true;
        if (layout) layoutInflight -= 1;
        busyDel(taskId);
        cleanup();
      },
    };
    jobs.push(entry);
    return {
      alive() {
        return epoch === generation && !entry.done;
      },
      finish() {
        entry.cleanup();
        jobs = jobs.filter((item) => item !== entry);
      },
    };
  }

  function settle() {
    epoch += 1;
    const batch = jobs.splice(0, jobs.length);
    for (const entry of batch) entry.cleanup();
  }

  function conflicts(events) {
    if (!jobs.length) return false;
    if (layoutInflight > 0 && events.some((event) => LAYOUT.has(event.type))) return true;
    return events.some((event) => isBusy(event.taskId));
  }

  function done(anim) {
    if (!anim || !anim.finished) return Promise.resolve(false);
    return anim.finished.then(
      () => true,
      () => false,
    );
  }

  function animate(el, keyframes, options) {
    if (!el || typeof el.animate !== "function") {
      return { finished: Promise.resolve(), cancel() {} };
    }
    return el.animate(keyframes, options);
  }

  function columnIds(cards) {
    const columns = new Map();
    for (const card of cards) {
      const list = columns.get(card.column) || [];
      list.push(card.id);
      columns.set(card.column, list);
    }
    return columns;
  }

  function prevStayer(ids, index, stayed) {
    for (let cursor = index - 1; cursor >= 0; cursor -= 1) {
      if (stayed.has(ids[cursor])) return ids[cursor];
    }
    return null;
  }

  function agentList(card) {
    return (card.agents || []).map((agent) => ({ id: agent.id, signal: agent.signal || "" }));
  }

  function diff(before, after) {
    const beforeCards = before.cards || [];
    const afterCards = after.cards || [];
    const beforeById = new Map(beforeCards.map((card) => [card.id, card]));
    const afterById = new Map(afterCards.map((card) => [card.id, card]));
    const beforeCols = columnIds(beforeCards);
    const afterCols = columnIds(afterCards);
    const stayed = new Set();
    for (const card of afterCards) {
      const prev = beforeById.get(card.id);
      if (prev && prev.column === card.column) stayed.add(card.id);
    }
    const events = [];
    for (const card of beforeCards) {
      if (!afterById.has(card.id)) events.push({ type: "archive", taskId: card.id });
    }
    for (const card of afterCards) {
      if (!beforeById.has(card.id)) events.push({ type: "create", taskId: card.id, column: card.column });
    }
    for (const card of afterCards) {
      const prev = beforeById.get(card.id);
      if (!prev) continue;
      const explained = () => events.some((event) => event.taskId === card.id);
      if (prev.column !== card.column) {
        events.push({ type: "move", taskId: card.id, from: prev.column, to: card.column });
      } else {
        const oldIds = beforeCols.get(card.column) || [];
        const newIds = afterCols.get(card.column) || [];
        const oldPrev = prevStayer(oldIds, oldIds.indexOf(card.id), stayed);
        const newPrev = prevStayer(newIds, newIds.indexOf(card.id), stayed);
        if (oldPrev !== newPrev) events.push({ type: "move", taskId: card.id, from: card.column, to: card.column });
      }
      if (prev.title !== card.title) {
        events.push({ type: "title", taskId: card.id, from: prev.title, to: card.title });
      }
      const wasWaiting = prev.wait || null;
      const isWaiting = card.wait || null;
      if (Boolean(wasWaiting) !== Boolean(isWaiting)) {
        events.push({ type: "wait", taskId: card.id, on: Boolean(isWaiting) });
      } else if (wasWaiting !== isWaiting) {
        events.push({ type: "reask", taskId: card.id });
      }
      const changedChips = fieldChipChanges(prev.chips, card.chips);
      if (changedChips.length) events.push({ type: "chip", taskId: card.id, keys: changedChips });
      const oldAgents = new Map(agentList(prev).map((agent) => [agent.id, agent.signal]));
      const newAgents = new Map(agentList(card).map((agent) => [agent.id, agent.signal]));
      for (const [id, signal] of newAgents) {
        if (!oldAgents.has(id)) {
          if (id.startsWith("agent:")) events.push({ type: "assign", taskId: card.id, agentId: id, on: true });
        } else if (signal === "working" && oldAgents.get(id) !== "working") {
          events.push({ type: "work", taskId: card.id, agentId: id });
        }
      }
      for (const id of oldAgents.keys()) {
        if (!newAgents.has(id) && id.startsWith("agent:")) {
          events.push({ type: "assign", taskId: card.id, agentId: id, on: false });
        }
      }
      if (!explained() && (prev.extra || "") !== (card.extra || "")) {
        events.push({ type: "update", taskId: card.id });
      }
    }
    return events;
  }

  function plan(before, after, ctx) {
    const state = ctx || {};
    const all = diff(before, after);
    const own = state.own || new Set();
    const events = all.filter((event) => !own.has(event.taskId));
    const now = state.now ?? 0;
    const inWindow = (state.recent || []).filter((stamp) => now - stamp < DUR.burstWindow);
    const quiet = Boolean(state.hidden || state.skipNext || now < (state.quietUntil || 0));
    const burst = all.length >= DUR.burstCount || inWindow.length + all.length >= DUR.burstCount;
    if (quiet) return { mode: "instant", reason: "quiet", events, all };
    if (all.length && burst) return { mode: "instant", reason: "burst", events, all };
    if (!events.length) return { mode: "instant", reason: "none", events, all };
    if (state.reduced) return { mode: "reduced", reason: "reduced", events, all };
    return { mode: "animate", reason: "animate", events, all };
  }

  function walk(node, visit) {
    for (const child of node.children || []) {
      visit(child);
      walk(child, visit);
    }
  }

  function find(node, pred) {
    let found = null;
    walk(node, (el) => {
      if (!found && pred(el)) found = el;
    });
    return found;
  }

  function findAll(node, pred) {
    const found = [];
    walk(node, (el) => {
      if (pred(el)) found.push(el);
    });
    return found;
  }

  function boardColumns(root) {
    return [...(root.children || [])].find((el) => el.id === "board-columns") || null;
  }

  function sectionsOf(columns) {
    if (!columns) return [];
    return [...columns.children].filter((el) => el.hasAttribute("data-column"));
  }

  function listOf(section) {
    return [...section.children].find((el) => el.hasAttribute("data-cards")) || null;
  }

  function articleOf(li) {
    return [...li.children].find((el) => el.hasAttribute("data-task")) || null;
  }

  function isSpacer(li) {
    return li.hasAttribute("data-motion-spacer");
  }

  function isHidden(li) {
    return li.hasAttribute("hidden") || li.hidden === true;
  }

  function isScreenReader(node) {
    return node.nodeType === 1 && node.classList.contains("sr-only");
  }

  function visibleTitle(link) {
    if (link.hasAttribute("data-motion-title")) return link.getAttribute("data-motion-title") || "";
    let text = "";
    for (const node of link.childNodes || []) {
      if (isScreenReader(node)) continue;
      text += node.textContent || "";
    }
    return text.trim();
  }

  function titleOf(article) {
    const link = find(article, (el) => el.hasAttribute("data-task-link"));
    if (!link) return "";
    return visibleTitle(link);
  }

  // The title link also carries `<span class="sr-only">. Labels: …</span>`.
  // Replacing textContent would paint that sentence on the card.
  function setVisibleTitle(link, title) {
    for (const child of [...(link.childNodes || [])]) {
      if (!isScreenReader(child)) child.remove();
    }
    const text = link.ownerDocument.createTextNode(title);
    const labels = [...(link.childNodes || [])].find(isScreenReader);
    if (labels) link.insertBefore(text, labels);
    else link.append(text);
  }

  function agentsOf(article) {
    const agents = [];
    for (const el of findAll(article, (node) => node.hasAttribute("data-assignee"))) {
      const id = el.dataset.assignee || "";
      if (id.startsWith("agent:")) agents.push({ id, signal: el.dataset.signal || "" });
    }
    const overflow = find(article, (el) => el.hasAttribute("data-assignee-overflow"));
    if (overflow) {
      const signal = overflow.dataset.signal || "";
      for (const id of (overflow.dataset.assigneeOverflow || "").split(",")) {
        if (id.startsWith("agent:")) agents.push({ id, signal });
      }
    }
    return agents;
  }

  function containsNode(root, target) {
    if (root === target) return true;
    for (const child of root.childNodes || []) {
      if (containsNode(child, target)) return true;
    }
    return false;
  }

  function extraOf(article) {
    const clone = article.cloneNode(true);
    find(clone, (el) => el.hasAttribute("data-task-link"))?.remove();
    find(clone, (el) => el.hasAttribute("data-assignee-row"))?.remove();
    const text = (clone.textContent || "").replace(/\s+/g, " ").trim();
    return text + "\n" + (article.dataset.activity || "");
  }

  // The card's open question (tasks/_wait_box.html), or null when it is not
  // waiting on anyone.
  function waitOf(article) {
    const box = find(article, (el) => el.hasAttribute("data-waitbox"));
    if (!box) return null;
    const question = find(box, (el) => el.hasAttribute("data-wait-question"));
    return ((question || box).textContent || "").replace(/\s+/g, " ").trim();
  }

  // The card's field chips (tasks/_field_chips.html, K257.4): key -> value.
  function chipsOf(article) {
    const chips = {};
    for (const chip of findAll(article, (el) => el.hasAttribute("data-field-chip"))) {
      chips[chip.getAttribute("data-field-chip")] = chip.getAttribute("data-field-chip-value") || "";
    }
    return chips;
  }

  // The keys of the chips that are new or show something else, in the
  // card's order. A chip that went away has nothing left to pop.
  function fieldChipChanges(before, after) {
    const old = before || {};
    return Object.keys(after || {}).filter((key) => old[key] !== after[key]);
  }

  function readBoard(root) {
    const cards = [];
    const counts = {};
    for (const section of sectionsOf(boardColumns(root))) {
      const column = section.dataset.column;
      const list = listOf(section);
      const count = find(section, (el) => el.id === "count-" + column);
      counts[column] = (count?.textContent || "").trim();
      if (!list) continue;
      for (const li of list.children) {
        if (isHidden(li) || isSpacer(li)) continue;
        const article = articleOf(li);
        if (!article) continue;
        cards.push({
          id: article.dataset.task,
          column,
          title: titleOf(article),
          agents: agentsOf(article),
          extra: extraOf(article),
          wait: waitOf(article),
          chips: chipsOf(article),
        });
      }
    }
    return { cards, counts };
  }

  function indexCards(root) {
    const map = new Map();
    for (const section of sectionsOf(boardColumns(root))) {
      const list = listOf(section);
      if (!list) continue;
      for (const li of [...list.children]) {
        const article = articleOf(li);
        if (!article) continue;
        map.set(article.dataset.task, { li, article, list, section });
      }
    }
    return map;
  }

  function copyAttrs(from, to) {
    const names = new Set(from.getAttributeNames());
    for (const name of [...to.getAttributeNames()]) {
      if (!names.has(name)) to.removeAttribute(name);
    }
    for (const name of names) {
      const value = from.getAttribute(name);
      if (to.getAttribute(name) !== value) to.setAttribute(name, value);
    }
  }

  function importTree(doc, node, swap) {
    if (swap && node === swap.from) return swap.to;
    if (node.nodeType === 3) return doc.importNode(node, true);
    const copy = doc.importNode(node, false);
    for (const child of node.childNodes || []) copy.append(importTree(doc, child, swap));
    return copy;
  }

  function adoptArticle(current, next) {
    copyAttrs(next, current);
    const doc = current.ownerDocument;
    const curLink = find(current, (el) => el.hasAttribute("data-task-link"));
    const nextLink = find(next, (el) => el.hasAttribute("data-task-link"));
    const swap = curLink && nextLink ? { from: nextLink, to: curLink } : null;
    if (swap) {
      copyAttrs(nextLink, curLink);
      const doc = current.ownerDocument;
      curLink.replaceChildren(...[...nextLink.childNodes].map((node) => doc.importNode(node, true)));
    }
    current.replaceChildren(...[...next.childNodes].map((node) => importTree(doc, node, swap)));
  }

  function placeholderKey(li) {
    if (li.hasAttribute("data-folded")) return "folded:" + (li.dataset.folded || "");
    if (li.hasAttribute("data-hidden-subtask")) return "hidden:" + (li.dataset.hiddenSubtask || "");
    return null;
  }

  function syncList(curList, nextList, index, used) {
    const doc = curList.ownerDocument;
    const placeholders = new Map();
    for (const li of [...curList.children]) {
      const key = placeholderKey(li);
      if (key) placeholders.set(key, li);
    }
    const ordered = [];
    for (const nextLi of [...nextList.children]) {
      const nextArticle = articleOf(nextLi);
      if (nextArticle) {
        const id = nextArticle.dataset.task;
        const found = index.get(id);
        if (found) {
          used.add(id);
          if (!isBusy(id)) adoptArticle(found.article, nextArticle);
          ordered.push(found.li);
          continue;
        }
        ordered.push(doc.importNode(nextLi, true));
        continue;
      }
      const key = placeholderKey(nextLi);
      const existing = key ? placeholders.get(key) : null;
      ordered.push(existing || doc.importNode(nextLi, true));
    }
    curList.replaceChildren(...ordered);
  }

  function syncSection(current, next, index, used) {
    copyAttrs(next, current);
    const curList = listOf(current);
    const nextList = listOf(next);
    if (curList && nextList) syncList(curList, nextList, index, used);
    const doc = current.ownerDocument;
    const before = [];
    const after = [];
    let seenList = false;
    for (const child of [...next.children]) {
      if (child === nextList) {
        seenList = true;
        continue;
      }
      (seenList ? after : before).push(doc.importNode(child, true));
    }
    if (curList) current.replaceChildren(...before, curList, ...after);
  }

  function syncChrome(current, next, curCols) {
    copyAttrs(next, current);
    const nextCols = boardColumns(next);
    const doc = current.ownerDocument;
    const children = [];
    for (const child of [...next.children]) {
      if (child === nextCols) children.push(curCols);
      else children.push(doc.importNode(child, true));
    }
    current.replaceChildren(...children);
  }

  function viewport(doc) {
    const board = doc.getElementById("board");
    const rect = board
      ? board.getBoundingClientRect()
      : { left: 0, top: 0, right: 1280, bottom: 800 };
    const view = doc.defaultView || {};
    const limitRight = view.innerWidth == null ? rect.right : view.innerWidth;
    const limitBottom = view.innerHeight == null ? rect.bottom : view.innerHeight;
    return {
      left: Math.max(rect.left, 0),
      top: Math.max(rect.top, 0),
      right: Math.min(rect.right, limitRight),
      bottom: Math.min(rect.bottom, limitBottom),
    };
  }

  function fullyVisible(rect, view) {
    return (
      rect.width > 0 &&
      rect.height > 0 &&
      rect.left >= view.left - 1 &&
      rect.right <= view.right + 1 &&
      rect.top >= view.top - 1 &&
      rect.bottom <= view.bottom + 1
    );
  }

  function findCard(root, id) {
    return find(root, (el) => el.getAttribute("data-task") === id);
  }

  function group(events) {
    const map = new Map();
    for (const event of events) {
      const list = map.get(event.taskId) || [];
      list.push(event);
      map.set(event.taskId, list);
    }
    return map;
  }

  function prepare(root, decision) {
    const index = indexCards(root);
    const prep = new Map();
    if (decision.mode !== "animate") return { index, prep };
    for (const [id, events] of group(decision.events)) {
      const found = index.get(id);
      if (!found) continue;
      const info = { events };
      const layout = events.some((event) => event.type === "move" || event.type === "archive");
      if (layout) {
        info.oldRect = found.article.getBoundingClientRect();
        info.oldList = found.list;
        info.oldIndex = [...found.list.children].indexOf(found.li);
        info.oldHeight = found.article.offsetHeight;
      }
      if (events.some((event) => event.type === "move")) info.clone = found.article.cloneNode(true);
      if (events.some((event) => event.type === "wait" && !event.on)) {
        const box = find(found.article, (el) => el.hasAttribute("data-waitbox"));
        if (box) {
          info.oldBox = box.cloneNode(true);
          info.boxIndex = [...found.article.children].indexOf(box);
          info.boxHeight = box.offsetHeight;
        }
      }
      const content = !events.some((event) => LAYOUT.has(event.type));
      if (content && events.some((event) => event.type === "assign")) {
        info.avatarRects = new Map();
        const row = find(found.article, (el) => el.hasAttribute("data-assignee-row"));
        const rowRect = row ? row.getBoundingClientRect() : { left: 0, top: 0 };
        for (const el of findAll(found.article, (node) => node.hasAttribute("data-assignee"))) {
          const rect = el.getBoundingClientRect();
          info.avatarRects.set(el.dataset.assignee, {
            left: rect.left - rowRect.left,
            top: rect.top - rowRect.top,
          });
        }
        info.ghosts = events
          .filter((event) => event.type === "assign" && !event.on)
          .map((event) => {
            const el = find(found.article, (node) => node.dataset.assignee === event.agentId);
            if (!el) return null;
            const rect = el.getBoundingClientRect();
            return {
              ghost: el.cloneNode(true),
              left: rect.left - rowRect.left,
              top: rect.top - rowRect.top,
            };
          })
          .filter(Boolean);
      }
      prep.set(id, info);
    }
    return { index, prep };
  }

  function morph(current, next, prepared) {
    const curCols = boardColumns(current);
    const nextCols = boardColumns(next);
    if (!curCols || !nextCols) return;
    syncChrome(current, next, curCols);
    const doc = current.ownerDocument;
    const curMap = new Map(sectionsOf(curCols).map((section) => [section.dataset.column, section]));
    const used = new Set();
    const ordered = [];
    for (const nextSec of sectionsOf(nextCols)) {
      const existing = curMap.get(nextSec.dataset.column);
      if (existing) {
        curMap.delete(nextSec.dataset.column);
        syncSection(existing, nextSec, prepared.index, used);
        ordered.push(existing);
      } else {
        ordered.push(doc.importNode(nextSec, true));
      }
    }
    const trailing = [...nextCols.children]
      .filter((el) => !el.hasAttribute("data-column"))
      .map((el) => doc.importNode(el, true));
    curCols.replaceChildren(...ordered, ...trailing);
    for (const section of curMap.values()) section.remove();
    return used;
  }

  function reinsertArchives(prepared, decision) {
    if (decision.mode !== "animate") return;
    for (const event of decision.events) {
      if (event.type !== "archive") continue;
      const info = prepared.prep.get(event.taskId);
      const found = prepared.index.get(event.taskId);
      if (!info || !found || !info.oldList.isConnected) continue;
      const ref = info.oldList.children[info.oldIndex] || null;
      info.oldList.insertBefore(found.li, ref);
    }
  }

  function clearBox(el) {
    if (!el) return;
    el.style.height = "";
    el.style.overflow = "";
  }

function playWash(articleEl, ctx) {
  let wash = null;
  const handle = job(() => {
    wash?.cancel();
  }, { taskId: articleEl.dataset.task });
  wash = animate(
      articleEl,
      [
        {
          borderColor: "var(--accent)",
          boxShadow:
            "inset 0 0 0 999px var(--accent-soft), 0 0 0 3px color-mix(in srgb, var(--accent) 14%, transparent)",
        },
        {
          borderColor: "var(--accent)",
          boxShadow:
            "inset 0 0 0 999px var(--accent-soft), 0 0 0 3px color-mix(in srgb, var(--accent) 14%, transparent)",
          offset: 0.25,
        },
        { borderColor: "var(--border)", boxShadow: "var(--shadow)" },
      ],
      { duration: DUR.wash, easing: EASE.exit },
    );
    done(wash).then(() => {
      if (handle.alive()) handle.finish();
    });
    trace(ctx, { type: "wash", taskId: articleEl.dataset.task });
  }

  function popCount(el) {
    const handle = job(() => anim.cancel());
    const anim = animate(
      el,
      [{ transform: "scale(1)" }, { transform: "scale(1.35)", offset: 0.4 }, { transform: "scale(1)" }],
      { duration: DUR.count, easing: EASE.enter },
    );
    done(anim).then(() => {
      if (handle.alive()) handle.finish();
    });
  }

  function popCounts(root, before) {
    for (const section of sectionsOf(boardColumns(root))) {
      const id = section.dataset.column;
      const el = find(section, (node) => node.id === "count-" + id);
      if (!el) continue;
      const nextText = (el.textContent || "").trim();
      if (before.counts[id] !== undefined && before.counts[id] !== nextText) popCount(el);
    }
  }

  function land(articleEl) {
    return animate(
      articleEl,
      [
        { transform: "scale(1.02)", boxShadow: "var(--shadow-lg)" },
        { transform: "none", boxShadow: "var(--shadow)" },
      ],
      { duration: DUR.land, easing: EASE.enter },
    );
  }

  async function playMove(info, found, ctx) {
    const { article: cardNode, li } = found;
    const doc = cardNode.ownerDocument;
    const anims = [];
    let landAnim = null;
    let spacer = null;
    const clone = info.clone;
    const reveal = () => {
      spacer?.remove();
      clearBox(li);
      cardNode.style.visibility = "";
      clone?.remove();
    };
    const handle = job(
      () => {
        for (const anim of anims) anim.cancel();
        landAnim?.cancel();
        reveal();
      },
      { layout: true, taskId: cardNode.dataset.task },
    );
    const nextRect = cardNode.getBoundingClientRect();
    const dx = nextRect.left - info.oldRect.left;
    const dy = nextRect.top - info.oldRect.top;
    const distance = Math.hypot(dx, dy);
    const view = viewport(doc);
    const travel = fullyVisible(info.oldRect, view) && fullyVisible(nextRect, view) && distance >= 2;
    if (!travel) {
      clone?.remove();
      const landed = land(cardNode);
      anims.push(landed);
      trace(ctx, { type: "land-only", taskId: cardNode.dataset.task });
      await done(landed);
      if (handle.alive()) handle.finish();
      return;
    }
    spacer = doc.createElement("li");
    spacer.setAttribute("data-motion-spacer", "");
    spacer.setAttribute("aria-hidden", "true");
    spacer.style.overflow = "hidden";
    spacer.style.height = info.oldHeight + "px";
    const ref = info.oldList.children[info.oldIndex] || null;
    if (info.oldList.isConnected) info.oldList.insertBefore(spacer, ref);
    const newHeight = cardNode.offsetHeight || info.oldHeight;
    li.style.overflow = "hidden";
    li.style.height = "0px";
    cardNode.style.visibility = "hidden";
    clone.removeAttribute("data-task");
    clone.removeAttribute("data-card");
    // The board card's id is how a label edit swaps that one card. A second
    // copy in the flying clone would make the swap hit the clone.
    clone.removeAttribute("id");
    clone.setAttribute("data-motion-clone", "");
    clone.setAttribute("aria-hidden", "true");
    clone.classList.add("board-motion-fly");
    clone.style.position = "fixed";
    clone.style.left = info.oldRect.left + "px";
    clone.style.top = info.oldRect.top + "px";
    clone.style.width = info.oldRect.width + "px";
    clone.style.height = info.oldRect.height + "px";
    clone.style.margin = "0";
    clone.style.zIndex = "25";
    clone.style.pointerEvents = "none";
    doc.body.append(clone);
    const duration = travelDuration(distance);
    anims.push(
      animate(spacer, [{ height: info.oldHeight + "px" }, { height: "0px" }], {
        duration,
        easing: EASE.move,
      }),
      animate(li, [{ height: "0px" }, { height: newHeight + "px" }], { duration, easing: EASE.move }),
      animate(
        clone,
        [
          { transform: "translate(0px, 0px) scale(1)", boxShadow: "var(--shadow)" },
          {
            transform: `translate(${dx * 0.18}px, ${dy * 0.18}px) scale(1.03)`,
            boxShadow: "var(--shadow-lg)",
            offset: 0.18,
          },
          { transform: `translate(${dx}px, ${dy}px) scale(1.02)`, boxShadow: "var(--shadow-lg)" },
        ],
        { duration, easing: EASE.move },
      ),
    );
    trace(ctx, { type: "flight-start", taskId: cardNode.dataset.task });
    await Promise.all(anims.map(done));
    if (!handle.alive()) return;
    reveal();
    landAnim = land(cardNode);
    await done(landAnim);
    if (handle.alive()) handle.finish();
  }

  async function playCreate(cardNode) {
    const li = cardNode.parentNode;
    if (!li) return;
    const anims = [];
    const handle = job(
      () => {
        for (const anim of anims) anim.cancel();
        clearBox(li);
        cardNode.style.opacity = "";
        cardNode.style.transform = "";
      },
      { layout: true, taskId: cardNode.dataset.task },
    );
    const height = cardNode.offsetHeight || li.offsetHeight;
    li.style.overflow = "hidden";
    li.style.height = "0px";
    anims.push(
      animate(li, [{ height: "0px" }, { height: height + "px" }], {
        duration: DUR.createGrow,
        easing: EASE.enter,
      }),
      animate(
        cardNode,
        [
          { opacity: 0, transform: "translateY(-6px) scale(0.98)" },
          { opacity: 1, transform: "none" },
        ],
        { duration: DUR.createIn, delay: DUR.createDelay, easing: EASE.enter, fill: "backwards" },
      ),
    );
    await Promise.all(anims.map(done));
    if (!handle.alive()) return;
    clearBox(li);
    handle.finish();
  }

  async function playArchive(found, info) {
    const { article: cardNode, li } = found;
    const anims = [];
    const handle = job(
      () => {
        for (const anim of anims) anim.cancel();
        li.remove();
      },
      { layout: true, taskId: cardNode.dataset.task },
    );
    const height = info.oldHeight || cardNode.offsetHeight;
    li.style.overflow = "hidden";
    li.style.height = height + "px";
    anims.push(
      animate(
        cardNode,
        [
          { opacity: 1, transform: "none" },
          { opacity: 0, transform: "scale(0.97)" },
        ],
        { duration: DUR.archiveOut, easing: EASE.exit, fill: "forwards" },
      ),
      animate(li, [{ height: height + "px" }, { height: "0px" }], {
        duration: DUR.archiveCollapse,
        delay: DUR.archiveOut - 60,
        easing: EASE.exit,
        fill: "forwards",
      }),
    );
    await Promise.all(anims.map(done));
    if (!handle.alive()) return;
    li.remove();
    handle.finish();
  }

  async function playTitle(cardNode, event, ctx) {
    const link = find(cardNode, (el) => el.hasAttribute("data-task-link"));
    if (!link) return;
    const anims = [];
    const handle = job(
      () => {
        for (const anim of anims) anim.cancel();
        setVisibleTitle(link, event.to);
        link.removeAttribute("aria-label");
        link.removeAttribute("data-motion-title");
      },
      { taskId: cardNode.dataset.task },
    );
    link.setAttribute("aria-label", event.to);
    link.setAttribute("data-motion-title", event.to);
    setVisibleTitle(link, event.from);
    trace(ctx, { type: "title-start", text: event.from, aria: event.to });
    const fade = animate(link, [{ opacity: 1 }, { opacity: 0 }], {
      duration: DUR.titleOut,
      easing: EASE.exit,
      fill: "forwards",
    });
    anims.push(fade);
    if (!(await done(fade)) || !handle.alive()) return;
    // A finished fill-forwards fade keeps painting opacity 0 over any inline
    // style: cancel it, or the title types in invisibly (K195).
    fade.cancel();
    const timing = typeTiming(event.to);
    const doc = link.ownerDocument;
    const labels = [...(link.childNodes || [])].find(isScreenReader) || null;
    for (const child of [...(link.childNodes || [])]) {
      if (child !== labels) child.remove();
    }
    const typed = doc.createElement("span");
    const caret = doc.createElement("span");
    caret.className = "card-title-caret";
    caret.setAttribute("aria-hidden", "true");
    const rest = doc.createElement("span");
    rest.className = "card-title-rest";
    rest.textContent = event.to;
    const place = (node) => (labels ? link.insertBefore(node, labels) : link.append(node));
    place(typed);
    place(caret);
    place(rest);
    const chars = [...event.to];
    for (let count = 1; count <= chars.length; count += 1) {
      await sleep(timing.per, ctx);
      if (!handle.alive()) return;
      typed.textContent = chars.slice(0, count).join("");
      rest.textContent = chars.slice(count).join("");
      trace(ctx, { type: "title-frame", laidOut: typed.textContent + rest.textContent });
    }
    await sleep(DUR.caret, ctx);
    if (!handle.alive()) return;
    setVisibleTitle(link, event.to);
    link.removeAttribute("aria-label");
    link.removeAttribute("data-motion-title");
    handle.finish();
  }

  async function playAssign(cardNode, events, info) {
    const row = find(cardNode, (el) => el.hasAttribute("data-assignee-row"));
    if (!row) return;
    const anims = [];
    const ghosts = info.ghosts || [];
    const handle = job(
      () => {
        for (const anim of anims) anim.cancel();
        for (const item of ghosts) item.ghost.remove();
        row.style.position = "";
      },
      { taskId: cardNode.dataset.task },
    );
    row.style.position = "relative";
    for (const item of ghosts) {
      item.ghost.setAttribute("data-motion-ghost", "");
      item.ghost.setAttribute("aria-hidden", "true");
      item.ghost.style.position = "absolute";
      item.ghost.style.left = item.left + "px";
      item.ghost.style.top = item.top + "px";
      item.ghost.style.margin = "0";
      row.append(item.ghost);
      anims.push(
        animate(
          item.ghost,
          [
            { transform: "scale(1)", opacity: 1 },
            { transform: "scale(0.3)", opacity: 0 },
          ],
          { duration: DUR.avatarOut, easing: EASE.exit, fill: "forwards" },
        ),
      );
    }
    for (const el of findAll(row, (node) => node.hasAttribute("data-assignee"))) {
      const id = el.dataset.assignee;
      if (!id.startsWith("agent:")) continue;
      if (events.some((event) => event.type === "assign" && event.on && event.agentId === id)) {
        anims.push(
          animate(
            el,
            [
              { transform: "scale(0.3)", opacity: 0 },
              { transform: "scale(1)", opacity: 1 },
            ],
            { duration: DUR.avatarIn, easing: EASE.pop, fill: "backwards" },
          ),
        );
        continue;
      }
      const old = info.avatarRects?.get(id);
      if (!old) continue;
      const rowRect = row.getBoundingClientRect();
      const rect = el.getBoundingClientRect();
      const dx = old.left - (rect.left - rowRect.left);
      const dy = old.top - (rect.top - rowRect.top);
      if (Math.abs(dx) + Math.abs(dy) > 0.5) {
        anims.push(
          animate(el, [{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "none" }], {
            duration: DUR.shift,
            easing: EASE.move,
          }),
        );
      }
    }
    await Promise.all(anims.map(done));
    if (!handle.alive()) return;
    for (const item of ghosts) item.ghost.remove();
    row.style.position = "";
    handle.finish();
  }

  function chipFor(articleEl, agentId) {
    const direct = find(articleEl, (el) => el.dataset.assignee === agentId);
    if (direct) return direct;
    return find(articleEl, (el) => (el.dataset.assigneeOverflow || "").split(",").includes(agentId));
  }

  function lapPath(articleEl, chip, badge) {
    const cardRect = articleEl.getBoundingClientRect();
    const chipRect = chip.getBoundingClientRect();
    const badgeRect = badge ? badge.getBoundingClientRect() : null;
    const x0 = chipRect.left - cardRect.left - 3;
    const y0 = chipRect.top - cardRect.top - 3;
    const x1 = x0 + (chipRect.width || chip.offsetWidth) + 6;
    const y1 = y0 + (chipRect.height || chip.offsetHeight) + 6;
    const radius = 10;
    const badgeX = badgeRect ? badgeRect.left + badgeRect.width / 2 - cardRect.left : x1;
    const badgeY = badgeRect ? badgeRect.top + badgeRect.height / 2 - cardRect.top : y1;
    const corner = Math.SQRT1_2 * radius;
    const mx = x1 - radius + corner;
    const my = y1 - radius + corner;
    return `M${badgeX},${badgeY} L${mx},${my} A${radius},${radius} 0 0 1 ${x1 - radius},${y1} H${x0 + radius} A${radius},${radius} 0 0 1 ${x0},${y1 - radius} V${y0 + radius} A${radius},${radius} 0 0 1 ${x0 + radius},${y0} H${x1 - radius} A${radius},${radius} 0 0 1 ${x1},${y0 + radius} V${y1 - radius} A${radius},${radius} 0 0 1 ${mx},${my} L${badgeX},${badgeY}`;
  }

  async function playWork(cardNode, agentId) {
    const chip = chipFor(cardNode, agentId);
    if (!chip) return;
    const badge = find(chip, (el) => el.classList.contains("avatar-signal"));
    const doc = cardNode.ownerDocument;
    const svg = doc.createElementNS ? doc.createElementNS("http://www.w3.org/2000/svg", "svg") : doc.createElement("svg");
    svg.classList.add("board-motion-lap");
    svg.setAttribute("aria-hidden", "true");
    svg.style.position = "absolute";
    svg.style.left = "0";
    svg.style.top = "0";
    svg.style.overflow = "visible";
    svg.style.pointerEvents = "none";
    svg.setAttribute("width", String(cardNode.offsetWidth || 0));
    svg.setAttribute("height", String(cardNode.offsetHeight || 0));
    const path = doc.createElementNS ? doc.createElementNS("http://www.w3.org/2000/svg", "path") : doc.createElement("path");
    path.setAttribute("d", lapPath(cardNode, chip, badge));
    path.setAttribute("pathLength", "1");
    path.setAttribute("stroke-dasharray", "0.4 2");
    path.setAttribute("stroke-dashoffset", "0.4");
    svg.append(path);
    cardNode.append(svg);
    if (badge) badge.classList.add("motion-hold");
    const anims = [
      animate(path, [{ strokeDashoffset: "0.4" }, { strokeDashoffset: "-1" }], {
        duration: DUR.trace,
        easing: EASE.trace,
      }),
    ];
    if (badge) {
      anims.push(
        animate(
          badge,
          [{ transform: "scale(0)" }, { transform: "scale(1.3)", offset: 0.6 }, { transform: "scale(1)" }],
          { duration: DUR.dotIn, delay: DUR.dotDelay, easing: EASE.enter, fill: "backwards" },
        ),
      );
    }
    const handle = job(
      () => {
        for (const anim of anims) anim.cancel();
        svg.remove();
        badge?.classList.remove("motion-hold");
      },
      { taskId: cardNode.dataset.task },
    );
    await Promise.all(anims.map(done));
    if (!handle.alive()) return;
    svg.remove();
    badge?.classList.remove("motion-hold");
    handle.finish();
  }

  async function playMoveThen(info, found, list, ctx) {
  const title = list.find((event) => event.type === "title");
  const link = title ? find(found.article, (el) => el.hasAttribute("data-task-link")) : null;
  // The flying clone was taken before the new title was adopted. Put the
  // old title back on the real card so it is what lands, then type the new
  // one. The accessible name is already the new title.
  if (link && title) {
    link.setAttribute("aria-label", title.to);
    link.setAttribute("data-motion-title", title.to);
    setVisibleTitle(link, title.from);
  }
  await playMove(info, found, ctx);
  const cardNode = found.article;
  if (!cardNode.isConnected) return;
  for (const event of list) {
    if (event.type === "title") await playTitle(cardNode, event, ctx);
    if (event.type === "work") await playWork(cardNode, event.agentId);
  }
  if (list.some((event) => event.type === "assign")) await playAssign(cardNode, list, info);
}

  function onScreen(el) {
    const rect = el.getBoundingClientRect();
    const view = viewport(el.ownerDocument);
    return (
      rect.width > 0 &&
      rect.right > view.left &&
      rect.left < view.right &&
      rect.bottom > view.top &&
      rect.top < view.bottom
    );
  }

  // A card that starts waiting on you: the white look fades into the amber
  // ring, which swells to 6px and settles at the waiting card's 3px, while
  // the wait box opens so the cards below slide instead of jumping. The
  // inset shadow paints over the card's background but under its content.
  async function playWaitOn(cardNode) {
    const box = find(cardNode, (el) => el.hasAttribute("data-waitbox"));
    if (!box || !onScreen(cardNode)) return;
    const anims = [];
    const handle = job(
      () => {
        for (const anim of anims) anim.cancel();
        clearBox(box);
      },
      { layout: true, taskId: cardNode.dataset.task },
    );
    const height = box.offsetHeight;
    box.style.overflow = "hidden";
    anims.push(
      animate(
        box,
        [
          { height: "0px", paddingTop: "0px", paddingBottom: "0px", marginTop: "0px", opacity: 0 },
          { height: height + "px", opacity: 1 },
        ],
        { duration: DUR.boxOpen, easing: EASE.enter },
      ),
      animate(
        cardNode,
        [
          {
            borderColor: "var(--border)",
            boxShadow: `inset 0 0 0 999px var(--surface), 0 0 0 0px ${WAIT_RING}`,
          },
          {
            borderColor: "var(--wait-border)",
            boxShadow: `inset 0 0 0 999px transparent, 0 0 0 6px ${WAIT_RING}`,
            offset: DUR.waitFade / DUR.waitSettle,
          },
          {
            borderColor: "var(--wait-border)",
            boxShadow: `inset 0 0 0 999px transparent, 0 0 0 3px ${WAIT_RING}`,
          },
        ],
        { duration: DUR.waitSettle, easing: EASE.enter },
      ),
    );
    await Promise.all(anims.map(done));
    if (!handle.alive()) return;
    clearBox(box);
    handle.finish();
  }

  // Answered or withdrawn by someone else: the old box (a clone the viewer
  // cannot reach) fades and collapses, and the amber fades out.
  async function playWaitOff(cardNode, info) {
    if (!info.oldBox || !onScreen(cardNode)) return;
    const ghost = info.oldBox;
    for (const el of [ghost, ...findAll(ghost, () => true)]) el.removeAttribute("data-live-key");
    ghost.setAttribute("data-motion-ghost", "");
    ghost.setAttribute("aria-hidden", "true");
    ghost.setAttribute("inert", "");
    ghost.style.overflow = "hidden";
    ghost.style.height = info.boxHeight + "px";
    const anims = [];
    const handle = job(
      () => {
        for (const anim of anims) anim.cancel();
        ghost.remove();
      },
      { layout: true, taskId: cardNode.dataset.task },
    );
    const ref = cardNode.children[info.boxIndex] || null;
    cardNode.insertBefore(ghost, ref);
    anims.push(
      animate(ghost, [{ opacity: 1 }, { opacity: 0 }], {
        duration: DUR.boxFade,
        easing: EASE.exit,
        fill: "forwards",
      }),
      animate(
        ghost,
        [
          { height: info.boxHeight + "px" },
          { height: "0px", paddingTop: "0px", paddingBottom: "0px", marginTop: "0px" },
        ],
        { duration: DUR.boxCollapse, easing: EASE.exit, fill: "forwards" },
      ),
      animate(
        cardNode,
        [
          {
            borderColor: "var(--wait-border)",
            boxShadow: `inset 0 0 0 999px var(--wait-soft), 0 0 0 3px ${WAIT_RING}`,
          },
          {
            borderColor: "var(--border)",
            boxShadow: `inset 0 0 0 999px transparent, 0 0 0 0px ${WAIT_RING}`,
          },
        ],
        { duration: DUR.waitFade, easing: EASE.exit },
      ),
    );
    await Promise.all(anims.map(done));
    if (!handle.alive()) return;
    ghost.remove();
    handle.finish();
  }

  // Asked again: only the new question fades in.
  async function playReask(cardNode) {
    const question = find(cardNode, (el) => el.hasAttribute("data-wait-question"));
    if (!question || !onScreen(cardNode)) return;
    let anim = null;
    const handle = job(() => anim?.cancel(), { taskId: cardNode.dataset.task });
    anim = animate(question, [{ opacity: 0 }, { opacity: 1 }], {
      duration: DUR.reask,
      easing: EASE.enter,
    });
    await done(anim);
    if (handle.alive()) handle.finish();
  }

  // A card field chip changed (K257.4): each changed chip pops in, from 85%
  // and faint to its size, over 320 ms on the enter curve.
  async function playFieldChips(cardNode, keys) {
    if (!onScreen(cardNode)) return;
    const wanted = new Set(keys);
    const chips = findAll(cardNode, (el) => wanted.has(el.getAttribute("data-field-chip")));
    if (!chips.length) return;
    const anims = [];
    const handle = job(() => anims.forEach((anim) => anim.cancel()), { taskId: cardNode.dataset.task });
    for (const chip of chips) {
      anims.push(
        animate(
          chip,
          [
            { transform: "scale(.85)", opacity: 0.3 },
            { transform: "scale(1)", opacity: 1 },
          ],
          { duration: DUR.fieldChip, easing: EASE.enter },
        ),
      );
    }
    await Promise.all(anims.map(done));
    if (handle.alive()) handle.finish();
  }

  // The top bar's Waiting on you count (tasks/_waiting_pill.html).
  // Focus on the Approve or Details of a box someone else just answered
  // would be lost with the box: give it to the card's title instead.
  function waitFocus(root, decision) {
    const doc = root.ownerDocument;
    const active = doc && doc.activeElement;
    if (!active) return null;
    for (const event of decision.all) {
      if (event.type !== "wait" || event.on) continue;
      const cardNode = findCard(root, event.taskId);
      const box = cardNode && find(cardNode, (el) => el.hasAttribute("data-waitbox"));
      if (box && containsNode(box, active)) return event.taskId;
    }
    return null;
  }

  function focusTitle(root, taskId) {
    if (!taskId) return;
    const link = find(root, (el) => el.getAttribute("data-task-link") === taskId);
    link?.focus?.({ preventScroll: true });
  }

function startWashes(root, decision, ctx) {
    const seen = new Set();
    for (const event of decision.events) {
      // A field chip changes at once under reduced motion (K257.4).
      if (event.type === "archive" || event.type === "chip" || WAIT.has(event.type)) {
        continue;
      }
      if (seen.has(event.taskId)) continue;
      seen.add(event.taskId);
      const cardNode = findCard(root, event.taskId);
      if (cardNode) playWash(cardNode, ctx);
    }
  }

  function startAnimations(root, decision, prepared, ctx) {
    const pending = [];
    const events = group(decision.events);
    for (const [id, list] of events) {
      const found = prepared.index.get(id);
      const info = prepared.prep.get(id);
      if (list.some((event) => event.type === "move") && found && info) {
        pending.push(playMoveThen(info, found, list, ctx));
        continue;
      }
      if (list.some((event) => event.type === "archive") && found && info) {
        pending.push(playArchive(found, info));
        continue;
      }
      if (list.some((event) => event.type === "create")) {
        const cardNode = findCard(root, id);
        if (cardNode) pending.push(playCreate(cardNode));
        continue;
      }
      const cardNode = found ? found.article : findCard(root, id);
      if (!cardNode) continue;
      for (const event of list) {
        if (event.type === "title") pending.push(playTitle(cardNode, event, ctx));
        if (event.type === "work") pending.push(playWork(cardNode, event.agentId));
        if (event.type === "update") playWash(cardNode, ctx);
        if (event.type === "wait" && event.on) pending.push(playWaitOn(cardNode));
        if (event.type === "wait" && !event.on) pending.push(playWaitOff(cardNode, info || {}));
        if (event.type === "reask") pending.push(playReask(cardNode));
        if (event.type === "chip") pending.push(playFieldChips(cardNode, event.keys));
      }
      if (list.some((event) => event.type === "assign")) pending.push(playAssign(cardNode, list, info || {}));
    }
    return pending;
  }

  function htmxOf(doc) {
    const view = doc && doc.defaultView;
    if (view && view.htmx) return view.htmx;
    if (typeof globalThis !== "undefined" && globalThis.htmx) return globalThis.htmx;
    return null;
  }

  // importNode does not initialise hx-get / hx-post. htmx.process does, and
  // htmx:load (sortable, open subtasks) must run after that.
  function processHtmx(node) {
    if (!node) return;
    const htmx = htmxOf(node.ownerDocument);
    if (htmx && typeof htmx.process === "function") htmx.process(node);
  }

  function notifyLoaded(root) {
    const htmx = htmxOf(root.ownerDocument);
    if (!htmx || typeof htmx.trigger !== "function") return;
    htmx.trigger(root, "htmx:load");
  }

  function restoreFocus(root, ctx) {
    if (!ctx.focusKey) return;
    const doc = root.ownerDocument;
    if (typeof doc.querySelector !== "function") return;
    doc.querySelector(ctx.focusKey)?.focus?.({ preventScroll: true });
  }

  function takeState(ctx, now) {
    const skip = skipNext;
    skipNext = false;
    return {
      now,
      quietUntil,
      skipNext: skip,
      hidden: Boolean(ctx.hidden),
      reduced: Boolean(ctx.reduced),
      own: ctx.own || new Set(),
      recent: recent.slice(),
    };
  }

  function remember(events, now) {
    recent = recent.filter((stamp) => now - stamp < DUR.burstWindow);
    for (let index = 0; index < events.length; index += 1) recent.push(now);
  }

  function decide(current, next, state) {
    const before = readBoard(current);
    const after = readBoard(next);
    return { ...plan(before, after, state), before, after };
  }

  async function run(current, next, ctx) {
    const now = nowOf(ctx);
    const state = takeState(ctx, now);
    let decision = decide(current, next, state);
    if (layoutInflight > 0 || conflicts(decision.all)) {
      settle();
      decision = decide(current, next, state);
    }
    remember(decision.all, now);
    const prepared = prepare(current, decision);
    const refocus = waitFocus(current, decision);
    morph(current, next, prepared);
    reinsertArchives(prepared, decision);
    focusTitle(current, refocus);
    let pending = [];
    if (decision.mode === "animate") {
      pending = startAnimations(current, decision, prepared, ctx);
      popCounts(current, decision.before);
      playPill(current.ownerDocument, ctx, decision);
      playMentions(current.ownerDocument, ctx, decision);
    } else if (decision.mode === "reduced") {
      startWashes(current, decision, ctx);
    } else {
      trace(ctx, { type: "instant", reason: decision.reason });
      playPill(current.ownerDocument, ctx, decision);
      playMentions(current.ownerDocument, ctx, decision);
    }
    playChip(current.ownerDocument, ctx, decision);
    processHtmx(current);
    for (const node of ctx.oob || []) processHtmx(node);
    notifyLoaded(current);
    await Promise.all(pending);
    restoreFocus(current, ctx);
  }

  // The top bar's Waiting pill (K161): amber is this board only, the other
  // boards a quiet gray +N. It is swapped out of band, so its before is
  // read ahead of that swap; it follows the board's guards.
  const PILL_NEUTRAL = {
    backgroundColor: "var(--surface)",
    borderColor: "var(--border)",
    color: "var(--text-2)",
  };
  const PILL_WARM = {
    backgroundColor: "var(--wait-soft)",
    borderColor: "var(--wait-border)",
    color: "var(--wait)",
  };

  function readPill(doc) {
    const pill = doc.getElementById("waiting-pill");
    if (!pill) return null;
    return {
      here: Number(pill.getAttribute("data-here")) || 0,
      elsewhere: Number(pill.getAttribute("data-elsewhere")) || 0,
    };
  }

  function playOnce(el, keyframes, options) {
    if (!el) return;
    const handle = job(() => anim.cancel());
    const anim = animate(el, keyframes, options);
    done(anim).then(() => {
      if (handle.alive()) handle.finish();
    });
  }

  // Someone else's change, outside a quiet window, a burst and reduced
  // motion (K162): never the viewer's own answer.
  function othersChanged(decision, ctx) {
    if (ctx.reduced) return false;
    return decision.reason === "animate" || (decision.reason === "none" && !decision.all.length);
  }

  function playPill(doc, ctx, decision) {
    const before = ctx.pillBefore;
    const after = readPill(doc);
    if (!before || !after || !othersChanged(decision, ctx)) return;
    const pill = doc.getElementById("waiting-pill");
    const part = (name) => find(pill, (el) => el.hasAttribute(name));
    if (!before.here && after.here) {
      playOnce(pill, [PILL_NEUTRAL, PILL_WARM], { duration: DUR.pillWarm, easing: EASE.enter });
      playOnce(part("data-waiting-here"), [{ transform: "scale(.6)" }, { transform: "scale(1)" }], {
        duration: DUR.pillWarm,
        easing: EASE.pop,
      });
    } else if (before.here && !after.here) {
      playOnce(pill, [PILL_WARM, PILL_NEUTRAL], { duration: DUR.pillCool, easing: EASE.exit });
    } else if (before.here !== after.here) {
      popCount(part("data-waiting-here"));
    }
    // Other boards stay quiet: the gray digits swap, no colour, no bump.
    if (after.elsewhere && after.elsewhere !== before.elsewhere) {
      playOnce(
        part("data-waiting-elsewhere"),
        [
          { opacity: 0, transform: "translateY(2px)" },
          { opacity: 1, transform: "none" },
        ],
        { duration: DUR.pillSwap, easing: EASE.enter },
      );
    }
  }

  // The top bar's @ button (K115.5, tasks/_mentions_button.html), also
  // swapped out of band: its accent count pops when it grows, on the
  // pill's terms (someone else, no quiet window, no reduced motion).
  function readMentions(doc) {
    const button = doc.getElementById("mentions-button");
    return button ? Number(button.getAttribute("data-new")) || 0 : null;
  }

  function playMentions(doc, ctx, decision) {
    const before = ctx.mentionsBefore;
    const after = readMentions(doc);
    if (before == null || after == null || after <= before || !othersChanged(decision, ctx)) return;
    const badge = find(doc.getElementById("mentions-button"), (el) => el.hasAttribute("data-mentions-new"));
    playOnce(
      badge,
      [{ transform: "scale(1)" }, { transform: "scale(1.35)", offset: 0.4 }, { transform: "scale(1)" }],
      { duration: DUR.mentionsPop, easing: EASE.enter },
    );
  }

  // The agents chip (K180, boards/agents_chip.js), also swapped out of
  // band: it moves on the same terms as the pill.
  function agentsChip() {
    return typeof globalThis !== "undefined" ? globalThis.AgentsChip : undefined;
  }

  function playChip(doc, ctx, decision) {
    const chip = agentsChip();
    if (!chip || !ctx.chipBefore) return;
    chip.afterSwap(doc, ctx.chipBefore, decision.mode !== "reduced" && othersChanged(decision, ctx));
  }

  function apply(current, next, ctx) {
    if (!current || !next) return Promise.resolve();
    return run(current, next, ctx || {});
  }

  function applyOob(parsed, live) {
    const swapped = [];
    if (typeof parsed.querySelectorAll !== "function") return swapped;
    for (const el of [...parsed.querySelectorAll("[hx-swap-oob]")]) {
      const spec = el.getAttribute("hx-swap-oob");
      el.removeAttribute("hx-swap-oob");
      const target = el.id ? live.getElementById(el.id) : null;
      if (!target) continue;
      if (spec === "innerHTML") {
        target.replaceChildren(...[...el.childNodes].map((node) => live.importNode(node, true)));
        swapped.push(target);
      } else if (spec === "true" || spec === "outerHTML") {
        const imported = live.importNode(el, true);
        target.replaceWith(imported);
        swapped.push(imported);
      }
    }
    return swapped;
  }

  function applyHtml(current, html, ctx) {
    const parsed = new DOMParser().parseFromString(html, "text/html");
    const pillBefore = readPill(current.ownerDocument);
    const mentionsBefore = readMentions(current.ownerDocument);
    const chipBefore = agentsChip()?.read(current.ownerDocument) ?? null;
    const oob = applyOob(parsed, current.ownerDocument);
    const next = parsed.getElementById("board-content");
    if (!next) return Promise.resolve();
    return apply(current, next, { ...(ctx || {}), oob, pillBefore, mentionsBefore, chipBefore });
  }

  return {
    EASE,
    DUR,
    travelDuration,
    typeTiming,
    diff,
    plan,
    readBoard,
    apply,
    applyHtml,
    boot,
    noteReconnect,
    settle,
    resetForTests,
  };
});
