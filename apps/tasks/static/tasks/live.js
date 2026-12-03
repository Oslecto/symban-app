// The open board updates itself (K38). It asks /b/<id>/live/?v=&since= for
// news: 204 while the board still has the version on screen, else the new
// #board-content plus the Waiting counter out of band (the same HTML the page
// renders). The page holds its first version in <main data-live-version>.
//
// When it asks (K38.5): as soon as the board's WebSocket (<main
// data-live-socket>, only when the server has a channel layer) says
// "board.changed", about 1 s after any change in the workspace. With the
// socket up, also every 60 s from the start of the last request (K353):
// the server sends that signal once and drops it on a failure, so a lost
// one shows within a minute (a 204 from a version read when nothing
// changed, 60 requests an hour per open tab). While the socket is down, or
// without one, every 8 s, so a change shows within the 10 s the card
// promises even with the request and the swap on top. At once when the tab
// comes back, the socket reconnects or the open card closes. Hidden tab: no requests, and the socket closed unless
// js/notify.js is listening on the open board (K238.2, K241): then it stays
// open so the chime comes at once, and each message only passes the news on.
//
// Every "board.changed" is passed on as a "symban:board-changed" event on
// the document, visible tab or not, for js/notify.js.
//
// The socket: a "ping" every 25 s (the proxy drops silent connections); no
// "pong" within 10 s counts as down. It reconnects after 1, 2, 5, 10, then
// 30 s, with jitter; at once after the server's 5-minute close (4000),
// which signs the session in again. 4401 is "signed out", 4404 "board gone".
//
// Never in the way of the person using the board:
// - one request at a time;
// - not while a card is being dragged or a request of the page is under way;
// - an answer that started before a change made here (a drag, a form) is
//   dropped and asked again, so the board never jumps back to how it was;
// - the swap waits while focus or typed text sits in a field, or a menu is
//   open; it is applied as soon as that ends;
// - focus goes back to the same control: a card's link, an element with an
//   id, or one with a data-live-key (+ Add task, a card's Approve and
//   Details, Archived); while focus sits on a control with none of these,
//   the swap waits, as it would lose it. The board keeps its scroll.
//   tasks/motion.js then plays the change (K159) unless it should be quiet:
//   first paint, a reconnect, a hidden tab, a burst, reduced motion, or
//   the viewer's own drag or edit.
//
// Changes by others are read out in #board-status (polite), at most once
// every 10 s (K39): an answer with news carries, hidden in the board, what
// others changed after `since`, two changes in full and a count of the rest
// (tasks/domain/announcements.py). `since` is the cursor of the last
// announcement, so what arrives during the 10 s adds up on the server and
// the next answer says it all; it is said when the 10 s are up.
//
// Cards others created, moved or edited after the page's last look (`seen`)
// come in X-Board-Changed-Tasks and get a 2px --accent outline (.card-updated,
// K40) for 15 s, again after every swap of the board; a new change restarts
// a card's 15 s. Opening or dragging the card removes it. A failed request shows #live-status ("Reconnecting…", then
// "Offline · showing data from HH:MM" with Retry) and backs off; signed out
// or a board gone stops it with #live-alert.
//
// Live updates paused (K354): the socket down for 15 s in a row while the
// poll answers shows a hollow ring and "Live updates paused" in
// #live-status; the board is still right, only slower. When it is due and
// what takes its place are the rules of tasks/live_status.js (K367); never
// on a page without a socket. When a message comes it fades out and
// #live-resumed says "Live updates resumed" once. The words never name the
// intervals, which K353 may change.
// A block: classic scripts share one global scope.
(function () {
  "use strict";
  const board = document.getElementById("board");

  function content() {
    return document.getElementById("board-content");
  }

  // The board content carries the view after a filter swap (K158.3); the main
  // element keeps the URL from the first paint.
  function liveUrl() {
    return content()?.dataset.liveUrl || board?.dataset.liveUrl || "";
  }

  const POLL_MS = 8000;
  const SAFETY_MS = 60000;
  const BUSY_RECHECK_MS = 1000;
  const BACKOFF_MS = [5000, 10000, 20000, 30000];
  const ANNOUNCE_EVERY_MS = 10000;
  const RECONNECT_MS = [1000, 2000, 5000, 10000, 30000];
  const HEARTBEAT_MS = 25000;
  const PONG_WAIT_MS = 10000;
  const STALL_CHECK_MS = 30000;
  const RESUMED_FOR_MS = 4000;
  const LEAVE_MS = 120;
  const PAUSED = "Live updates paused";
  const CLOSE_EXPIRED = 4000;
  const CLOSE_SIGNED_OUT = 4401;
  const CLOSE_NOT_FOUND = 4404;

  const socketPath = board?.dataset.liveSocket;
  let socket = null;
  let socketUp = false;
  let socketFailures = 0;
  let reconnectTimer = null;
  let heartbeat = null;
  let pongTimer = null;

  let version = board?.dataset.liveVersion || "";
  let cursor = board?.dataset.liveCursor || "";
  // Tasks this viewer just changed. The next live swap applies them without
  // motion: the drag or the edit already was the motion (K159).
  const ownTasks = new Set();
  // The page's last look: the cursor of the last answer it showed.
  let seen = cursor;
  let timer = null;
  let inFlight = false;
  let stopped = false;
  // Bumped when a change made on this page starts and when it ends.
  let localChanges = 0;
  let pendingLocal = 0;
  let failingSince = null;
  let failures = 0;
  let lastSeen = new Date();
  let lastAnnounce = 0;
  // What others changed that the live region has not said yet, and the
  // cursor to move `since` to once it has.
  let pending = null;
  let announceTimer = null;

  const status = document.getElementById("live-status");
  const resumedBox = document.getElementById("live-resumed");
  // Live updates paused (K354): the rules' state (tasks/live_status.js) and
  // the timer of its `dueAt`.
  let pause = LiveStatus.IDLE;
  let slowTimer = null;
  let leaveTimer = null;
  let resumedTimer = null;
  const alertBox = document.getElementById("live-alert");
  const boardStatus = document.getElementById("board-status");

  function schedule(ms) {
    clearTimeout(timer);
    timer = !stopped && document.visibilityState === "visible" ? setTimeout(check, ms) : null;
  }

  // Only fields on screen: text left in a closed "+ Add task" must not hold
  // the board back forever.
  function hasTypedText(root) {
    return [...root.querySelectorAll("input:not([type=hidden]), textarea")].some(
      (field) => field.value.trim() !== "" && isShown(field),
    );
  }

  // checkVisibility() also rules out a closed <details>; Safari before 17.4
  // lacks it, where an element with no box counts as hidden.
  function isShown(element) {
    if (element.checkVisibility) return element.checkVisibility();
    return !element.closest("[hidden], details:not([open]) > :not(summary)") && element.getClientRects().length > 0;
  }

  // Swapping now would lose what the person is doing.
  function busy() {
    const root = content();
    if (!root) return true;
    if (document.querySelector(".sortable-chosen")) return true;
    if (document.querySelector("details[data-menu][open]")) return true;
    const active = document.activeElement;
    if (root.contains(active) && active.matches("input, textarea, select")) return true;
    if (root.contains(active) && focusKey() === null) return true;
    return hasTypedText(root);
  }

  // How to find a control again in swapped-in content, the one rule for the
  // board and the modal: its card link, its data-live-key (which names what
  // it acts on, e.g. approve-<request id>), or its id. Null when it has none.
  function stableKey(element) {
    if (element.dataset.taskLink) return `[data-task-link="${element.dataset.taskLink}"]`;
    if (element.dataset.liveKey) return `[data-live-key="${CSS.escape(element.dataset.liveKey)}"]`;
    return element.id ? `#${CSS.escape(element.id)}` : null;
  }

  function focusKey() {
    const active = document.activeElement;
    return content()?.contains(active) ? stableKey(active) : null;
  }

  function prefersReduced() {
    return typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  function noteOwnTask(path) {
    const match = String(path || "").match(/\/t\/(\d+)(?:\/|\?|$)/);
    if (match) ownTasks.add(match[1]);
  }

  function swap(html) {
    const key = focusKey();
    const { scrollTop, scrollLeft } = board;
    const root = content();
    const own = new Set(ownTasks);
    ownTasks.clear();
    if (root && window.BoardMotion) {
      window.BoardMotion.applyHtml(root, html, {
        own,
        reduced: prefersReduced(),
        hidden: document.visibilityState !== "visible",
        focusKey: key,
      });
    } else if (root) {
      htmx.swap(root, html, { swapStyle: "outerHTML" });
    }
    board.scrollTop = scrollTop;
    board.scrollLeft = scrollLeft;
    if (key) document.querySelector(key)?.focus({ preventScroll: true });
    // A deleted label leaves the old id in the address bar. The swapped board
    // knows the ids that still exist; keep the path (a task deep link stays).
    const queryString = content()?.dataset.viewQuery;
    if (queryString !== undefined && location.search !== queryString) {
      history.replaceState(null, "", location.pathname + queryString);
    }
  }

  // An answer with news: `text` is what others changed since the last
  // announcement ("" for nothing), as of `newCursor`.
  function heard(text, newCursor) {
    if (!text) {
      pending = null;
      cursor = newCursor || cursor;
      return;
    }
    pending = { text, cursor: newCursor || cursor };
    announce(true);
  }

  // `fromAnswer`: called by the answer itself, not by the timer.
  function announce(fromAnswer = false) {
    clearTimeout(announceTimer);
    if (!pending || !boardStatus) return;
    const wait = lastAnnounce + ANNOUNCE_EVERY_MS - Date.now();
    // A request under way asked since the current cursor: moving it now would
    // make its answer repeat what is said here. Its answer replaces `pending`.
    if (wait > 0 || (inFlight && !fromAnswer)) {
      announceTimer = setTimeout(() => announce(), Math.max(wait, BUSY_RECHECK_MS));
      return;
    }
    const { text } = pending;
    cursor = pending.cursor;
    pending = null;
    lastAnnounce = Date.now();
    // Emptied first so the same sentence twice is read out twice.
    boardStatus.textContent = "";
    setTimeout(() => {
      boardStatus.textContent = text;
    }, 50);
  }

  // --- Cards others changed (K40) ----------------------------------------
  const OUTLINE_MS = 15000;
  // Task id → when its outline goes.
  const outlined = new Map();
  let outlineTimer = null;

  // Put the outline on the cards that keep it, off the rest; after any swap.
  function outline() {
    clearTimeout(outlineTimer);
    const now = Date.now();
    for (const [id, until] of outlined) if (until <= now) outlined.delete(id);
    document.querySelectorAll("[data-card].card-updated").forEach((card) => {
      if (!outlined.has(card.dataset.task)) card.classList.remove("card-updated");
    });
    for (const id of outlined.keys()) {
      document.querySelector(`[data-card][data-task="${CSS.escape(id)}"]`)?.classList.add("card-updated");
    }
    if (outlined.size) outlineTimer = setTimeout(outline, Math.min(...outlined.values()) - now);
  }

  function outlineChanged(ids) {
    const until = Date.now() + OUTLINE_MS;
    for (const id of (ids || "").split(",")) if (id) outlined.set(id, until);
    outline();
  }

  function unoutline(id) {
    if (id && outlined.delete(id)) outline();
  }

  function time(date) {
    return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }

  function quiet() {
    return prefersReduced() || document.visibilityState !== "visible";
  }

  // Rendered only when the words change: role="status" then says each state
  // once, not at every retry, and a focused Retry stays where it is.
  function showStatus(text, withRetry) {
    if (!status) return;
    const leaving = status.classList.contains("live-leave");
    if (status.dataset.shown === text && !leaving) return;
    clearTimeout(leaveTimer);
    const entering = leaving || !status.hasChildNodes();
    status.classList.remove("live-leave", "live-enter");
    status.dataset.shown = text;
    status.removeAttribute("title");
    status.replaceChildren(...statusParts(text, withRetry));
    if (entering && !quiet()) {
      void status.offsetWidth; // restarts the animation
      status.classList.add("live-enter");
    }
  }

  function showSlow() {
    showStatus(PAUSED, false);
    status?.setAttribute("title", "The board still refreshes every few seconds and reconnects on its own.");
  }

  // Fades out, at once when quiet.
  function clearStatus() {
    if (!status?.hasChildNodes() || status.classList.contains("live-leave")) return;
    if (quiet()) return emptyStatus();
    status.classList.remove("live-enter");
    status.classList.add("live-leave");
    leaveTimer = setTimeout(emptyStatus, LEAVE_MS);
  }

  function emptyStatus() {
    if (!status) return;
    clearTimeout(leaveTimer);
    delete status.dataset.shown;
    status.removeAttribute("title");
    status.classList.remove("live-enter", "live-leave");
    status.replaceChildren();
  }

  function statusParts(text, withRetry) {
    const paused = text === PAUSED;
    const dot = document.createElement("span");
    dot.className = paused ? "live-ring" : "h-2 w-2 flex-none rounded-full bg-idle";
    dot.setAttribute("aria-hidden", "true");
    const label = document.createElement("span");
    label.className = "max-sm:sr-only";
    label.textContent = text;
    const parts = [dot, label];
    if (paused) {
      const more = document.createElement("span");
      more.className = "sr-only";
      more.textContent = ". The board still refreshes every few seconds.";
      parts.push(more);
    }
    if (withRetry) {
      const retry = document.createElement("button");
      retry.type = "button";
      retry.textContent = "Retry";
      retry.className =
        "min-h-7 rounded-[var(--radius-sm)] border border-border bg-surface px-2 text-[12px] font-semibold text-text hover:border-border-strong";
      retry.addEventListener("click", () => check());
      parts.push(retry);
    }
    return parts;
  }

  function online() {
    failures = 0;
    failingSince = null;
    lastSeen = new Date();
    if (LiveStatus.notice(pause.slow, failingSince, Date.now()) === "paused") showSlow();
    else clearStatus();
  }

  // --- Live updates paused (K354) -----------------------------------------
  function socketDown(code) {
    pause = LiveStatus.closed(pause, code, document.visibilityState === "visible", Date.now());
    if (pause.dueAt === null) return;
    clearTimeout(slowTimer);
    slowTimer = setTimeout(goSlow, Math.max(0, pause.dueAt - Date.now()));
  }

  function goSlow() {
    pause = LiveStatus.due(pause);
    if (LiveStatus.notice(pause.slow, failingSince, Date.now()) === "paused") showSlow();
  }

  // A message: the socket works, live updates are back.
  function socketWorks() {
    clearTimeout(slowTimer);
    const wasSlow = pause.slow;
    pause = LiveStatus.IDLE;
    if (!wasSlow) return;
    if (failingSince === null) clearStatus();
    if (!resumedBox) return;
    clearTimeout(resumedTimer);
    resumedBox.textContent = "Live updates resumed";
    resumedTimer = setTimeout(() => {
      resumedBox.textContent = "";
    }, RESUMED_FOR_MS);
  }

  // A hidden tab or a stopped board: nothing to say, nothing to resume.
  function forgetSlow() {
    clearTimeout(slowTimer);
    const wasSlow = pause.slow;
    pause = LiveStatus.IDLE;
    if (!wasSlow) return;
    if (failingSince === null) emptyStatus();
  }

  function failed() {
    failures += 1;
    failingSince ??= Date.now();
    const offline = LiveStatus.notice(pause.slow, failingSince, Date.now()) === "offline";
    showStatus(offline ? `Offline · showing data from ${time(lastSeen)}` : "Reconnecting…", offline);
    schedule(BACKOFF_MS[Math.min(failures, BACKOFF_MS.length) - 1]);
  }

  function stop(message, link) {
    stopped = true;
    clearTimeout(timer);
    closeSocket();
    forgetSlow();
    emptyStatus();
    if (!alertBox) return;
    alertBox.replaceChildren(message);
    if (link) {
      const a = document.createElement("a");
      a.href = link.href;
      a.textContent = link.text;
      a.className = "underline";
      alertBox.append(" ", a);
    }
    alertBox.hidden = false;
  }

  function signedOut() {
    const next = encodeURIComponent(location.pathname + location.search);
    stop("You were signed out.", { href: `/login/?next=${next}`, text: "Sign in again" });
  }

  // The URL may carry the board's view already (?subtasks=hide, K82;
  // ?labels=, K158.3). Read it each time: a filter swap updates #board-content.
  function query() {
    const target = new URL(liveUrl(), location.href);
    if (version) target.searchParams.set("v", version);
    if (cursor) target.searchParams.set("since", cursor);
    if (seen) target.searchParams.set("seen", seen);
    return target.href;
  }

  async function check() {
    clearTimeout(timer);
    timer = null;
    if (stopped || document.visibilityState !== "visible") return;
    if (inFlight || pendingLocal || busy()) {
      schedule(BUSY_RECHECK_MS);
      return;
    }
    inFlight = true;
    try {
      await poll();
    } catch (error) {
      // A network error, or one reading or swapping the answer: show it and
      // try again with the backoff, never stop in silence.
      console.error(error);
      failed();
    } finally {
      inFlight = false;
    }
  }

  async function poll() {
    const startedAt = localChanges;
    const startedTime = Date.now();
    // An expired session answers 401 to HX-Request (core.middleware,
    // K214.2); manual: any redirect is still never followed.
    const response = await fetch(query(), { redirect: "manual", headers: { "HX-Request": "true" } });
    if (response.status === 401) return signedOut();
    if (response.status === 404) return stop("This board is no longer available.");
    if (!response.ok) return failed();
    online();
    // The newest version heard of, for tasks/modal.js (K89.2): a task read
    // ahead under another version is not shown. Written as soon as it is
    // known, before any swap, so a click in between never gets the old one.
    board.dataset.liveVersion = response.headers.get("X-Board-Version") || board.dataset.liveVersion;
    // Started before a change made here: it may show the board as it was.
    if (startedAt !== localChanges || pendingLocal) return schedule(BUSY_RECHECK_MS);
    let news = null;
    if (response.status === 200) {
      modalStale = true;
      const html = await response.text();
      if (busy()) return schedule(BUSY_RECHECK_MS);
      swap(html);
      news = content()?.querySelector("[data-live-announcement]")?.textContent ?? "";
      seen = response.headers.get("X-Board-Cursor") || seen;
      outlineChanged(response.headers.get("X-Board-Changed-Tasks"));
    }
    if (modalStale) await refreshModal();
    version = response.headers.get("X-Board-Version") || version;
    if (news !== null) heard(news, response.headers.get("X-Board-Cursor"));
    // With the socket up its signal brings changes and the safety check
    // catches a lost one; a part of the modal held back is tried sooner.
    const every = socketUp && !modalStale ? SAFETY_MS : POLL_MS;
    schedule(Math.max(0, every - (Date.now() - startedTime)));
  }

  // --- The board's WebSocket (K38.5) ---------------------------------------
  function stopHeartbeat() {
    clearInterval(heartbeat);
    clearTimeout(pongTimer);
  }

  function startHeartbeat(ws) {
    stopHeartbeat();
    heartbeat = setInterval(() => {
      ws.send("ping");
      clearTimeout(pongTimer);
      pongTimer = setTimeout(() => ws.close(), PONG_WAIT_MS);
    }, HEARTBEAT_MS);
  }

  function closeSocket() {
    clearTimeout(reconnectTimer);
    stopHeartbeat();
    if (!socket) return;
    const closing = socket;
    socket = null;
    socketUp = false;
    closing.close(1000);
  }

  function reconnectLater(code) {
    const base = code === CLOSE_EXPIRED ? 0 : RECONNECT_MS[Math.min(socketFailures, RECONNECT_MS.length - 1)];
    socketFailures += code === CLOSE_EXPIRED ? 0 : 1;
    clearTimeout(reconnectTimer);
    reconnectTimer = setTimeout(connect, base * (0.75 + Math.random() * 0.5));
  }

  let socketOpened = false;

  // js/notify.js needs the socket in a hidden tab while it listens (K238.2).
  function wanted() {
    return document.visibilityState === "visible" || Boolean(window.SymbanNotify?.listening());
  }

  function connect() {
    if (!socketPath || socket || stopped || !wanted()) return;
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${scheme}://${location.host}${socketPath}`);
    socket = ws;
    ws.addEventListener("open", () => {
      socketUp = true;
      // The first open is the page load (already inside the quiet window).
      // A later open is a reconnect: the backlog must not play as a tour.
      if (socketOpened) window.BoardMotion?.noteReconnect();
      socketOpened = true;
      clearTimeout(slowTimer);
      pause = LiveStatus.opened(pause);
      startHeartbeat(ws);
      check();
    });
    ws.addEventListener("message", (event) => {
      // Only a message proves the socket works: an open that closes at once
      // keeps backing off instead of reconnecting every second.
      socketFailures = 0;
      socketWorks();
      if (event.data === "pong") return clearTimeout(pongTimer);
      document.dispatchEvent(new CustomEvent("symban:board-changed"));
      check();
    });
    ws.addEventListener("close", (event) => {
      if (socket !== ws) return; // closed on purpose (hidden tab, stop)
      const wasUp = socketUp;
      socket = null;
      socketUp = false;
      stopHeartbeat();
      if (event.code === CLOSE_SIGNED_OUT) return signedOut();
      if (event.code === CLOSE_NOT_FOUND) return stop("This board is no longer available.");
      // Down: the 8 s poll keeps the ceiling until it is back, in place of
      // the 60 s safety check. Each failed reconnect closes again: a poll
      // already due is not pushed back.
      if (timer === null || wasUp) schedule(POLL_MS);
      socketDown(event.code);
      reconnectLater(event.code);
    });
  }

  // --- The open task modal (K38.4) ---------------------------------------
  // When the board changed, the open modal re-reads its task (/t/<id>/live/)
  // and swaps each part below, except what the person is using: a title or
  // description being edited (a note says when someone else changed it), a
  // part holding focus on a control, a reply typed or options changed in the
  // wait box (a note says when that request changed). The comment box is never swapped. A part
  // held back is tried again at the next check.
  const MODAL_PARTS = [
    "task-title-field",
    "task-modal-bar-title",
    "task-column-name",
    "task-archived-note",
    "task-dependency-banner",
    "task-wait-slot",
    "task-description-field",
    "task-long-fields",
    "task-fields",
    "task-breadcrumb",
    "task-subtasks",
    "task-parent",
    "task-dependencies",
    "task-timeline",
    "assignees",
    "attachments",
    "move-to",
    "task-archive",
    "task-labels",
  ];
  let modalStale = false;

  function openModal() {
    const dialog = document.getElementById("task-modal");
    return dialog?.open ? dialog : null;
  }

  function note(part, kind, text, theirs) {
    let box = part.querySelector(`[data-live-note="${kind}"]`);
    if (!box) {
      box = document.createElement("div");
      box.dataset.liveNote = kind;
      box.setAttribute("role", "status");
      box.className =
        "mb-2 rounded-[var(--radius-sm)] border border-border bg-surface px-2.5 py-2 text-[13px] text-text";
      part.prepend(box);
    }
    const message = document.createElement("p");
    message.textContent = text;
    const parts = [message];
    if (theirs !== undefined) {
      const details = document.createElement("details");
      details.className = "mt-1";
      const summary = document.createElement("summary");
      summary.className = "cursor-pointer text-xs font-semibold text-accent";
      summary.textContent = "Show their version";
      const pre = document.createElement("pre");
      pre.className = "mt-1 whitespace-pre-wrap font-mono text-xs text-text-2 [overflow-wrap:anywhere]";
      pre.textContent = theirs;
      details.append(summary, pre);
      parts.push(details);
    }
    box.replaceChildren(...parts);
  }

  function editing(part) {
    const form = part.querySelector("form[data-inline-edit]");
    return form && !form.hidden ? form : null;
  }

  // A reply in progress in the wait box: text typed, or options checked or
  // unchecked (K381: a tap on a phone leaves no focus to hold the part).
  function answering(part) {
    const typed = Boolean(part.querySelector("textarea")?.value.trim());
    return typed || Boolean(window.Choices?.changed(part));
  }

  // What a person started in a subtask part and has not sent (K54.4): text in
  // "Add subtask", or a Parent or a dependency (K212) picked but not added.
  // Held with or without focus, as the re-read would put the field back to
  // empty / "None".
  const UNSENT_PARTS = ["task-subtasks", "task-parent", "task-dependencies"];

  function sentValue(select) {
    return (select.querySelector("option[selected]") ?? select.options[0])?.value ?? "";
  }

  function unsentChoice(part) {
    if (!UNSENT_PARTS.includes(part.id)) return false;
    return [...part.querySelectorAll("input:not([type=hidden]), select")].some((field) =>
      field.tagName === "SELECT" ? field.value !== sentValue(field) : field.value.trim() !== "",
    );
  }

  // The parts' buttons (Move, Add, an assignee's ×, the title's edit button)
  // have no id: a focused control is found again in the new part by what it
  // does, never by its text, which the change itself may have changed.
  const CONTROLS = "a[href], button, input, select, textarea, summary, [tabindex]";

  // The modal's controls without a stable key are matched by what they do.
  function controlKey(element) {
    const stable = stableKey(element);
    if (stable) return stable;
    return [
      element.tagName,
      element.getAttribute("type"),
      element.getAttribute("name"),
      element.getAttribute("value"),
      element.getAttribute("aria-label"),
      element.getAttribute("aria-describedby"),
      element.hasAttribute("data-edit"),
    ].join("|");
  }

  function sameControl(part, key) {
    const matches = [...part.querySelectorAll(CONTROLS)].filter((e) => controlKey(e) === key);
    return matches.length === 1 ? matches[0] : null;
  }

  // True when the part was swapped (or needs nothing), false when held back.
  function applyPart(current, fresh) {
    if (!current || !fresh) return true;
    const form = editing(current);
    if (form) {
      const theirs = fresh.querySelector("form[data-inline-edit]")?.dataset.original;
      if (theirs !== undefined && theirs !== form.dataset.original && theirs !== current.dataset.theirs) {
        current.dataset.theirs = theirs;
        // Inside the form: a click on "Show their version" then stays inside
        // it, so the inline editor does not take it for leaving and save.
        note(
          form,
          "conflict",
          "Someone changed this while you were editing. Your text is kept; saving replaces their version.",
          theirs,
        );
      }
      return false;
    }
    if (current.id === "task-wait-slot" && answering(current)) {
      const action = (root) => root.querySelector("form")?.getAttribute("action") ?? "";
      if (action(fresh) !== action(current)) note(current, "request", "This request changed.");
      return false;
    }
    if (current.outerHTML === fresh.outerHTML) return true;
    if (unsentChoice(current)) return false;
    const active = document.activeElement;
    const focused = current.contains(active) ? active : null;
    // A field in use, or a control the new part does not have once: wait,
    // as the swap would drop focus to <body>.
    if (focused?.matches("input, textarea, select")) return false;
    // A replaced approval request's Approve (approve-<old id>) has no match
    // in the new part, so the part waits: Enter never approves unseen text.
    const key = focused ? controlKey(focused) : null;
    if (key && !sameControl(fresh, key)) return false;
    const partId = current.id;
    htmx.swap(current, fresh.outerHTML, { swapStyle: "outerHTML" });
    const part = document.getElementById(partId);
    if (key && part) sameControl(part, key)?.focus({ preventScroll: true });
    return true;
  }

  async function refreshModal() {
    const dialog = openModal();
    if (!dialog) {
      modalStale = false;
      return;
    }
    // Still the skeleton (K89.1): nothing to swap yet. Stays stale, so the
    // next check re-reads the real modal, whose GET may predate this change.
    if (dialog.hasAttribute("data-skeleton")) return;
    const startedAt = localChanges;
    let response;
    try {
      response = await fetch(dialog.dataset.liveUrl, { redirect: "manual", headers: { "HX-Request": "true" } });
    } catch (error) {
      console.error(error);
      return;
    }
    if (response.status === 401) return signedOut();
    if (dialog !== openModal()) return;
    if (response.status === 404) {
      const gone = dialog.querySelector("#task-modal-gone");
      if (gone) {
        gone.textContent = "This task is no longer available.";
        gone.hidden = false;
      }
      modalStale = false;
      return;
    }
    if (!response.ok) return;
    const fresh = new DOMParser().parseFromString(await response.text(), "text/html");
    // A change made in the modal meanwhile: this answer may be older than it.
    if (startedAt !== localChanges || pendingLocal || dialog !== openModal()) return;
    window.CompactCard?.prepareFresh(fresh, dialog);
    let held = false;
    for (const id of MODAL_PARTS) {
      if (!applyPart(document.getElementById(id), fresh.getElementById(id))) held = true;
    }
    modalStale = held;
  }

  function localChangeStarted() {
    localChanges += 1;
    pendingLocal += 1;
  }

  function localChangeEnded() {
    localChanges += 1;
    pendingLocal = Math.max(0, pendingLocal - 1);
  }

  if (liveUrl()) {
    window.BoardMotion?.boot();
    // A change made on this page: any htmx request but a GET, and a card drag
    // (tasks/drag.js says so with these events). K103: a request ends on its
    // xhr's loadend, which always fires (an answer, an error, an abort, a
    // timeout), not on htmx:afterRequest: htmx fires that on the element that
    // asked, and from a modal closed meanwhile it never reaches the body.
    // beforeSend, not beforeRequest, so a request that is never sent counts
    // for nothing.
    document.body.addEventListener("htmx:beforeSend", (event) => {
      if (event.detail.requestConfig?.verb === "get") return;
      localChangeStarted();
      noteOwnTask(event.detail.requestConfig?.path);
      event.detail.xhr.addEventListener("loadend", localChangeEnded, { once: true });
    });
    document.addEventListener("board:change-started", localChangeStarted);
    // K40: opening a card (its link covers it) or dragging it ends its outline.
    document.addEventListener("click", (event) => {
      unoutline(event.target.closest?.("[data-task-link]")?.dataset.taskLink);
    });
    document.addEventListener("board:drag-started", (event) => {
      unoutline(event.detail.taskId);
      if (event.detail.taskId) ownTasks.add(String(event.detail.taskId));
    });
    // Any swap of the board (columns, the modal's re-fetch) draws new cards.
    htmx.onLoad(() => {
      if (outlined.size) outline();
    });
    document.addEventListener("board:change-ended", localChangeEnded);
    // A change that moves cards by itself ("Move to <column>" on a parent,
    // tasks/subtasks.js): ask now instead of at the next signal.
    document.addEventListener("board:refresh", () => check());
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") {
        connect();
        check();
      } else {
        clearTimeout(timer);
        timer = null;
        forgetSlow();
        if (!wanted()) closeSocket();
      }
    });
    if (socketPath) connect();
    schedule(POLL_MS);
    // K70: a card becomes stalled with time alone, which no socket message
    // announces. The board names the first such moment (#board-content
    // data-stalls-at, epoch seconds); once it has passed, ask, as the poll
    // would. Read every 30 s rather than timed once, so any swap of the
    // board (columns, live, drag) is picked up.
    // K180: the same for the agents chip (data-refresh-at), whose rule and
    // words move with time; the version does not, so forget it and ask
    // for the whole board.
    setInterval(() => {
      const at = Number(content()?.dataset.stallsAt) * 1000;
      const chipAt = Number(document.getElementById("agents-chip")?.dataset.refreshAt) * 1000;
      if (chipAt && Date.now() >= chipAt) version = "";
      if ((at && Date.now() >= at) || (chipAt && Date.now() >= chipAt)) check();
    }, STALL_CHECK_MS);
  }
})();
