// What the open board tells the person (K232.2, K238.2, K241; Design on
// K232 and K238, the owner on K241: the board, not only the open card). While a
// tab has a board open, with or without a card over it, in front or in the
// background, when someone mentions them on any card of that board or an
// agent asks for approval on one:
// - the chime (js/chime.js) plays at once if "Play a sound" is on, with or
//   without browser notifications;
// - a browser notification shows if "Browser notifications" is on, this
//   browser allows it and the tab is hidden or without focus. It is silent
//   when the chime played, so the system adds no second sound. A click
//   opens the card.
//
// - When to read the board's notifications (the script's data-url): at
//   once (300 ms, to fold a burst) when the board's socket says something
//   changed in the workspace (tasks/live.js passes it on as
//   "symban:board-changed"; live.js keeps the socket open in a hidden tab
//   while listening() is true); and every 30 s as a fallback, every 5 s
//   with the tab in front and no socket. The endpoint answers 204 while
//   both choices are off (and for an archived board); reading goes on, so
//   turning them on in another tab reaches a board that is already open.
// - The first answer only records what is there: opening the board,
//   reloading the page, or turning notifications on never alerts about
//   what already existed.
// - The cursor ({m: newest mention, a: newest request}) lives in
//   localStorage per person and board and is written before alerting,
//   under a per-board lock (navigator.locks). A read waits for the one
//   before it, in this tab or another, and then reads the cursor it left:
//   a socket message, the poll and several tabs never alert twice about
//   one event, and an event that lands during another read is not lost.
// - One event: who and what; more in one read: "N new on <board>", opening
//   the newest one's card.
// - Browsers keep audio silent until the person touches the page: the first
//   pointer or key press unlocks it. Until then the chime does not play and
//   nothing throws.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.SymbanNotify = api;
  if (typeof document !== "undefined") api.start(document);
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const TICK = 5000;
  const SLOW_TICKS = 6; // 30 s with a socket or a hidden tab
  const SETTLE = 300;
  const CLIP = 100;

  function highest(items) {
    return items.reduce((most, item) => Math.max(most, item.id), 0);
  }

  function newest(data) {
    return { m: highest(data.mentions), a: highest(data.approvals) };
  }

  // The cursor after a first read: what the board has now, never behind
  // what this browser already saw.
  function baseline(stored, data) {
    const now = newest(data);
    if (!stored) return now;
    return { m: Math.max(stored.m, now.m), a: Math.max(stored.a, now.a) };
  }

  function after(items, id, kind) {
    return items
      .filter((item) => item.id > id)
      .sort((x, y) => x.id - y.id)
      .map((item) => ({ kind, tag: `${kind}-${item.id}`, item }));
  }

  // What came after `cursor`, oldest first, and the cursor past it.
  function newEvents(cursor, data) {
    const events = [
      ...after(data.mentions, cursor.m, "mention"),
      ...after(data.approvals, cursor.a, "approval"),
    ];
    return { cursor: baseline(cursor, data), events };
  }

  function clip(text) {
    return text.length > CLIP ? text.slice(0, CLIP - 1) + "…" : text;
  }

  function cardLine(item) {
    return `${item.task_key} · ${item.task_title}`;
  }

  // Where a click goes: the event's card, at its comment or its request.
  function target({ kind, item }) {
    return {
      anchor: kind === "mention" ? `entry-${item.id}` : "task-wait-slot",
      url: item.url,
      taskId: item.task_id,
    };
  }

  function message(data, events) {
    if (events.length > 1) {
      const last = newest(data);
      return {
        title: `${events.length} new on ${data.board_name}`,
        body: [...new Set(events.map(({ item }) => cardLine(item)))].join("\n"),
        tag: `board-${data.board_id}-${last.m}-${last.a}`,
        ...target(events[events.length - 1]),
      };
    }
    const [event] = events;
    const mentioned = event.kind === "mention";
    const { item } = event;
    return {
      title: mentioned ? `${item.author} mentioned you` : `${item.agent} needs your approval`,
      body: `${cardLine(item)}\n${clip(mentioned ? item.preview : item.question)}`,
      tag: event.tag,
      ...target(event),
    };
  }

  function cursorKey(person, boardId) {
    return `symban-notify-${person}-board-${boardId}`;
  }

  function shouldShow(visibility, focused) {
    return visibility !== "visible" || !focused;
  }

  // How to alert about new events: the chime stands on its own (K238.2);
  // the notification needs the choice, the permission and a tab behind.
  function decide({ sound, browser, permission, visibility, focused }) {
    return {
      chime: sound,
      notification: browser && permission === "granted" && shouldShow(visibility, focused),
    };
  }

  // Whether the open board answers (one of the choices is on), for live.js
  // to keep the board's socket open in a hidden tab.
  let answering = () => false;

  function listening() {
    return answering();
  }

  function start(doc) {
    const root = doc.defaultView;
    const script = doc.currentScript;
    if (!script) return;
    const { person, icon, board, url } = script.dataset;
    if (!board || !url) return;
    const key = cursorKey(person, board);
    let based = false;
    let soon = null;
    let ticks = 0;
    let live = false;
    let gone = false;
    // Without navigator.locks, this tab's reads still go one at a time.
    let queue = Promise.resolve();

    answering = () => live;

    function load() {
      try {
        return JSON.parse(root.localStorage.getItem(key));
      } catch {
        // No storage (private mode, blocked site data) or a bad value: start over.
        return null;
      }
    }

    function save(cursor) {
      try {
        root.localStorage.setItem(key, JSON.stringify(cursor));
      } catch {
        // Without storage each tab keeps only its first read's base; the tag
        // still stops the same event showing twice.
      }
    }

    function hasSocket() {
      return doc.querySelector("main[data-live-socket]") !== null;
    }

    // The card already open in the modal: scroll to the event. Else open
    // it (/t/<id>/ is the board with that card over it).
    function reveal(note) {
      root.focus();
      const dialog = doc.querySelector("dialog#task-modal[open]");
      if (dialog && dialog.dataset.taskId === String(note.taskId)) {
        doc.getElementById(note.anchor)?.scrollIntoView({ block: "center" });
      } else {
        root.location.assign(note.url);
      }
    }

    function show(note, silent) {
      const options = { body: note.body, tag: note.tag, icon, silent };
      const shown = new root.Notification(note.title, options);
      shown.onclick = () => {
        reveal(note);
        shown.close();
      };
    }

    // The chime plays only once audio is unlocked (ready); otherwise the
    // notification keeps the system's own sound.
    function alert(data, events) {
      const chime = root.SymbanChime;
      const choice = decide({
        sound: data.sound,
        browser: data.browser,
        permission: "Notification" in root ? root.Notification.permission : "unsupported",
        visibility: doc.visibilityState,
        focused: doc.hasFocus(),
      });
      const played = choice.chime && Boolean(chime?.ready());
      if (played) chime.play();
      if (choice.notification) show(message(data, events), played);
    }

    async function read() {
      let response;
      try {
        response = await root.fetch(url, { headers: { Accept: "application/json" } });
      } catch {
        return; // Offline for now: the next read tries again.
      }
      if (response.status !== 200) {
        // 404: the board is gone, quiet from now on. 204 (both choices
        // off, or an archived board) keeps reading: the person may turn
        // them on in another tab.
        live = false;
        gone = response.status === 404;
        return;
      }
      live = true;
      const data = await response.json();
      const stored = load();
      if (!based || !stored) {
        based = true;
        save(baseline(stored, data));
        return;
      }
      const { cursor, events } = newEvents(stored, data);
      save(cursor);
      if (events.length) alert(data, events);
    }

    function reader() {
      if (gone) return Promise.resolve();
      if (!root.navigator.locks) {
        const next = queue.then(read);
        queue = next.catch(() => undefined); // a failed read must not stop the next
        return next;
      }
      return root.navigator.locks.request(`symban-notify-board-${board}`, read);
    }

    function tick() {
      ticks += 1;
      const fast = !hasSocket() && doc.visibilityState === "visible";
      if (fast || ticks % SLOW_TICKS === 0) reader();
    }

    function changed() {
      clearTimeout(soon);
      soon = setTimeout(reader, SETTLE);
    }

    const unlock = () => root.SymbanChime?.unlock();
    doc.addEventListener("pointerdown", unlock);
    doc.addEventListener("keydown", unlock);
    doc.addEventListener("symban:board-changed", changed);
    reader();
    setInterval(tick, TICK);
  }

  return { baseline, newEvents, message, cursorKey, shouldShow, decide, listening, start };
});
