// The @ autocomplete (K115.6) of the task modal's comment box and
// description (textarea[data-mention]). Typing @ at the start, after a
// space or a line break, or after "(" lists who can be mentioned: the
// workspace's people and the board's active agents (#mention-candidates,
// JSON from the list_mentionable use case), in one list ranked by how the
// name matches (see matches), at most 8, with each avatar copied from
// #mention-avatars (tasks/_avatar.html). Choosing one writes the raw token
// `@[Name](agent:12) `; the textarea stays plain text, and the server checks
// the mention when the text is saved (InvalidMention).
//
// ARIA 1.2 combobox: the textarea is the combobox, the list a listbox whose
// active option is aria-activedescendant (focus never leaves the
// field). #mention-live says how many
// match and who was mentioned.
//
// Keyboard, only while the list is open: Up/Down choose, Enter or Tab
// insert, Esc closes the list (not the modal, not the description's edit).
// With it closed every key does what it did before: Enter is a line break,
// Ctrl/Cmd+Enter posts or saves (Ctrl+Enter with the list open closes it
// and posts). A click on an option inserts it without taking focus from the
// field; leaving the field closes the list unless focus came back to it.
//
// The list floats (K231): position:fixed right below the @ (or above it,
// see place), so it never grows the modal or the board nor scrolls them. It
// stays inside the <dialog>, in the top layer above the backdrop; no
// ancestor may get a transform, filter or contain, which would pin a fixed
// box to that ancestor instead of the viewport. The @'s box comes from a
// hidden mirror of the textarea.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.Mentions = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const MAX = 8;
  const KINDS = ["person", "agent"];
  const TAGS = { person: "Person", agent: "Agent" };
  // What may sit right before the @ (nothing, a space, a line break, "("),
  // and what the query may hold: no space, no @, no brackets, so a written
  // mention or an email address never reopens the list.
  const BEFORE = /(^|[\s(])$/;
  const QUERY = /^[^\s@[\]()]*$/;

  // The @ the caret is typing a mention after, and the query so far.
  function queryAt(text, caret) {
    const start = text.lastIndexOf("@", caret - 1);
    if (start < 0) return null;
    const query = text.slice(start + 1, caret);
    if (!QUERY.test(query) || !BEFORE.test(text.slice(0, start))) return null;
    return { start, query };
  }

  // What starts a word inside a name: "Ana Lima", "joe.smith", "ops-bot".
  const WORD_START = /[\s.-]/;

  // Text as matched: lower case, no accents. `starts`/`ends` say where each
  // folded character came from in the text, so a hit found in the folded
  // name is highlighted on the name as written.
  function fold(text) {
    let folded = "";
    const starts = [];
    const ends = [];
    let index = 0;
    for (const char of text) {
      const plain = char.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
      for (let i = 0; i < plain.length; i++) {
        starts.push(index);
        ends.push(index + char.length);
      }
      folded += plain;
      index += char.length;
    }
    return { folded, starts, ends };
  }

  // How well a folded name holds the query (K352): 0 starts with it, 1 has a
  // word that starts with it, 2 holds it anywhere; null, not at all.
  function rank(name, wanted) {
    const first = name.indexOf(wanted);
    if (first < 0) return null;
    if (first === 0) return { rank: 0, at: 0 };
    for (let at = first; at >= 0; at = name.indexOf(wanted, at + 1)) {
      if (WORD_START.test(name[at - 1])) return { rank: 1, at };
    }
    return { rank: 2, at: first };
  }

  // Who the query finds, at most 8, in any case and without accents: people
  // and agents together by rank; within a rank people before agents, each in
  // the order given (by name). `at` and `length` are the hit in the name.
  function matches(candidates, query) {
    const wanted = fold(query).folded;
    const found = [];
    candidates.forEach((candidate, order) => {
      const name = fold(candidate.name);
      const hit = rank(name.folded, wanted);
      if (!hit) return;
      const at = wanted ? name.starts[hit.at] : 0;
      const length = wanted ? name.ends[hit.at + wanted.length - 1] - at : 0;
      found.push({ candidate, at, length, rank: hit.rank, order });
    });
    const kind = (match) => KINDS.indexOf(match.candidate.kind);
    found.sort((a, b) => a.rank - b.rank || kind(a) - kind(b) || a.order - b.order);
    return found.slice(0, MAX);
  }

  // The raw token: the label may not hold brackets nor a line break
  // (core/rich_text.MENTION), the chip shows the current name anyway.
  function token(candidate) {
    const label = candidate.name.replace(/[[\]]/g, "").replace(/\s+/g, " ").trim();
    return `@[${label || candidate.kind}](${candidate.ref}) `;
  }

  function insert(text, start, caret, candidate) {
    const written = token(candidate);
    return { text: text.slice(0, start) + written + text.slice(caret), caret: start + written.length };
  }

  function countText(count) {
    const noun = count === 1 ? "suggestion" : "suggestions";
    return `${count} ${noun}. Up and down to choose, Enter to insert.`;
  }

  function mentionedText(candidate) {
    return `${candidate.name} mentioned.`;
  }

  // Where the list floats (K231), in viewport pixels: right below the @
  // (`anchor`, its box), or above it when the room below is short and the
  // room above is bigger; `maxHeight` is the room on that side, so a list
  // that fits on neither side shrinks. Sideways it starts at the @ and stays
  // 8px inside the viewport. `viewport` is the box the person sees
  // ({top, left, width, height}, see visibleBox): on a phone with the
  // keyboard open it is only part of the page (K297).
  //
  // K234: `side`, when given, is the side the open list already took. It is
  // kept, so filtering never makes the list jump across the @: its edge at
  // the @ stays put and a list too tall for that side scrolls inside. Only
  // when that side has less room than one option (a scroll, a phone's
  // keyboard) does the list move to the other side.
  const GAP = 4;
  const EDGE = 8;
  const MIN_ROOM = 44;
  const OTHER = { below: "above", above: "below" };

  function place({ anchor, list, viewport, side }) {
    const room = {
      below: viewport.top + viewport.height - EDGE - (anchor.bottom + GAP),
      above: anchor.top - GAP - (viewport.top + EDGE),
    };
    const right = viewport.left + viewport.width - list.width - EDGE;
    const left = Math.max(viewport.left + EDGE, Math.min(anchor.left, right));
    let chosen = side;
    if (!chosen) chosen = list.height <= room.below || room.below >= room.above ? "below" : "above";
    else if (room[chosen] < MIN_ROOM) chosen = OTHER[chosen];
    if (chosen === "below") {
      return { top: anchor.bottom + GAP, left, maxHeight: room.below, side: "below" };
    }
    const shown = Math.min(list.height, room.above);
    return { top: anchor.top - GAP - shown, left, maxHeight: room.above, side: "above" };
  }

  // K297: the part of the layout viewport (`layout`, {width, height}) the
  // person sees, in the coordinates of fixed boxes and
  // getBoundingClientRect. iOS keeps both on the layout viewport while the
  // keyboard or a zoom shows only part of it: `view` is
  // window.visualViewport (null where there is none).
  function visibleBox(view, layout) {
    if (!view) return { top: 0, left: 0, width: layout.width, height: layout.height };
    const top = Math.max(0, view.offsetTop);
    const left = Math.max(0, view.offsetLeft);
    const bottom = Math.min(layout.height, view.offsetTop + view.height);
    const right = Math.min(layout.width, view.offsetLeft + view.width);
    return { top, left, width: right - left, height: bottom - top };
  }

  const api = { MAX, queryAt, matches, token, insert, countText, mentionedText, place, visibleBox };
  if (typeof document === "undefined") return api;

  // The open list: its field, the @ position and what it shows.
  let open = null;

  function listOf(input) {
    return document.getElementById(`${input.id}-mentions`);
  }

  function enhance(input) {
    if (input.hasAttribute("data-mention-ready")) return;
    const list = document.createElement("ul");
    list.id = `${input.id}-mentions`;
    list.className = "mention-list";
    list.setAttribute("role", "listbox");
    list.setAttribute("aria-label", "People and agents to mention");
    list.hidden = true;
    // Next to the field, inside its dialog; where it shows is position().
    (input.closest(".comment-box") ?? input).after(list);
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-expanded", "false");
    input.setAttribute("aria-controls", list.id);
    input.setAttribute("data-mention-ready", "");
  }

  function enhanceIn(root) {
    if (root.matches?.("textarea[data-mention]")) enhance(root);
    root.querySelectorAll?.("textarea[data-mention]").forEach(enhance);
  }

  function say(text) {
    const live = document.getElementById("mention-live");
    if (live && live.textContent !== text) live.textContent = text;
  }

  function candidatesFor(input) {
    const data = input.closest("dialog")?.querySelector("#mention-candidates");
    return data ? JSON.parse(data.textContent) : [];
  }

  function avatarOf(input, ref) {
    const avatars = input.closest("dialog")?.querySelector("#mention-avatars");
    const holder = avatars?.content.querySelector(`[data-ref="${ref}"]`);
    return holder?.firstElementChild?.cloneNode(true) ?? null;
  }

  function nameOf(match) {
    const { at, length } = match;
    const name = document.createElement("span");
    name.className = "mention-name";
    const text = match.candidate.name;
    if (length === 0) {
      name.textContent = text;
      return name;
    }
    const hit = document.createElement("mark");
    hit.className = "mention-hit";
    hit.textContent = text.slice(at, at + length);
    name.append(text.slice(0, at), hit, text.slice(at + length));
    return name;
  }

  function tagOf(candidate) {
    const tag = document.createElement("span");
    tag.className =
      candidate.kind === "agent"
        ? `tl-tag tl-tag-agent mention-tag mention-c-${candidate.color || "slate"}`
        : "tl-tag tl-tag-muted mention-tag";
    tag.textContent = TAGS[candidate.kind];
    return tag;
  }

  function draw() {
    const { input, list, found } = open;
    const rows = found.map((match, index) => {
      const option = document.createElement("li");
      option.id = `${list.id}-${index}`;
      option.setAttribute("role", "option");
      option.className = "mention-opt";
      option.dataset.index = String(index);
      const avatar = avatarOf(input, match.candidate.ref);
      if (avatar) option.append(avatar);
      option.append(nameOf(match), tagOf(match.candidate));
      return option;
    });
    list.replaceChildren(...rows);
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
    position();
    if (open) activate(0);
  }

  // What shapes the text in a textarea, copied onto its mirror.
  const MIRRORED = [
    "fontFamily",
    "fontSize",
    "fontStyle",
    "fontVariant",
    "fontWeight",
    "fontStretch",
    "lineHeight",
    "letterSpacing",
    "wordSpacing",
    "textTransform",
    "textIndent",
    "tabSize",
    "wordBreak",
    "overflowWrap",
    "direction",
    "paddingTop",
    "paddingRight",
    "paddingBottom",
    "paddingLeft",
  ];
  let mirror = null;

  // The @ at `start` in the viewport ({top, bottom, left}), or null when it
  // is scrolled out of the field or the field out of its dialog. The mirror
  // lays out the text before the @ at the field's content width; a fixed
  // box, so it never adds to the page's scroll.
  function anchorOf(input, start) {
    if (!mirror) {
      mirror = document.createElement("div");
      mirror.setAttribute("aria-hidden", "true");
      mirror.style.cssText =
        "position:fixed;top:0;left:0;visibility:hidden;pointer-events:none;white-space:pre-wrap;box-sizing:content-box;border:0;margin:0;overflow:hidden";
      document.body.append(mirror);
    }
    const style = getComputedStyle(input);
    for (const name of MIRRORED) mirror.style[name] = style[name];
    const sideways = parseFloat(style.paddingLeft) + parseFloat(style.paddingRight);
    mirror.style.width = `${input.clientWidth - sideways}px`;
    const at = document.createElement("span");
    at.textContent = "@";
    mirror.replaceChildren(input.value.slice(0, start), at);
    const box = input.getBoundingClientRect();
    const top = box.top + input.clientTop + at.offsetTop - input.scrollTop;
    const anchor = {
      top,
      bottom: top + at.offsetHeight,
      left: box.left + input.clientLeft + at.offsetLeft - input.scrollLeft,
    };
    const frame = input.closest("dialog")?.getBoundingClientRect() ?? box;
    const shown = Math.max(box.top, frame.top) <= anchor.top && anchor.bottom <= Math.min(box.bottom, frame.bottom);
    return shown ? anchor : null;
  }

  // Floats the open list at its @, or closes it when the @ is out of sight.
  function position() {
    const { input, list, start } = open;
    const anchor = anchorOf(input, start);
    if (!anchor) {
      close();
      return;
    }
    list.style.removeProperty("--mention-room");
    const layout = { width: document.documentElement.clientWidth, height: window.innerHeight };
    const viewport = visibleBox(window.visualViewport, layout);
    const size = { width: list.offsetWidth, height: list.offsetHeight };
    const spot = place({ anchor, list: size, viewport, side: open.side });
    open.side = spot.side;
    list.style.top = `${spot.top}px`;
    list.style.left = `${spot.left}px`;
    list.style.setProperty("--mention-room", `${spot.maxHeight}px`);
  }

  // Scrolling the modal, the board or the field, resizing, or a phone's
  // keyboard moves the @: follow it, once a frame.
  let queued = false;
  function follow(event) {
    if (!open || queued || event.target === open.list) return;
    queued = true;
    requestAnimationFrame(() => {
      queued = false;
      if (open) position();
    });
  }

  function activate(index) {
    open.active = index;
    for (const option of open.list.querySelectorAll("[role=option]")) {
      const on = option.dataset.index === String(index);
      option.setAttribute("aria-selected", on ? "true" : "false");
      if (on) {
        open.input.setAttribute("aria-activedescendant", option.id);
        reveal(option);
      }
    }
  }

  // Scrolls the list, and only the list, to show the option: scrollIntoView
  // would also scroll the modal or the board.
  function reveal(option) {
    const list = open.list;
    const bottom = option.offsetTop + option.offsetHeight;
    if (option.offsetTop < list.scrollTop) list.scrollTop = option.offsetTop;
    else if (bottom > list.scrollTop + list.clientHeight) list.scrollTop = bottom - list.clientHeight;
  }

  function close() {
    if (!open) return;
    const { input, list } = open;
    open = null;
    list.hidden = true;
    list.replaceChildren();
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  }

  // Opens, refreshes or closes the list for where the caret is now.
  function update(input) {
    const caret = input.selectionStart;
    const at = caret === input.selectionEnd ? queryAt(input.value, caret) : null;
    if (!at) {
      close();
      return;
    }
    const found = matches(candidatesFor(input), at.query);
    if (found.length === 0) {
      close();
      say("No one to mention matches.");
      return;
    }
    if (open && open.input !== input) close();
    // Filtering at the same @ keeps the side the list opened on (K234).
    const side = open && open.start === at.start ? open.side : null;
    open = { input, list: listOf(input), start: at.start, found, active: 0, side };
    draw();
    say(countText(found.length));
  }

  function choose(index) {
    const { input, start, found } = open;
    const candidate = found[index].candidate;
    const caret = input.selectionStart;
    close();
    input.setSelectionRange(start, caret);
    // insertText keeps the browser's undo and fires `input`; where it is
    // gone, write the value instead.
    if (!document.execCommand("insertText", false, token(candidate))) {
      const written = insert(input.value, start, caret, candidate);
      input.value = written.text;
      input.setSelectionRange(written.caret, written.caret);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    }
    say(mentionedText(candidate));
  }

  // Capture: runs before inline_edit.js and comment.js, so a key the list
  // uses never also cancels the edit, closes the modal or posts.
  document.addEventListener(
    "keydown",
    (event) => {
      if (!open || event.target !== open.input || event.isComposing) return;
      const count = open.found.length;
      const plain = !(event.ctrlKey || event.metaKey || event.altKey || event.shiftKey);
      if (event.key === "ArrowDown" && plain) activate((open.active + 1) % count);
      else if (event.key === "ArrowUp" && plain) activate((open.active - 1 + count) % count);
      else if ((event.key === "Enter" || event.key === "Tab") && plain) choose(open.active);
      else if (event.key === "Escape") close();
      else {
        // Ctrl+Enter and the rest: the list closes, the key does its job.
        if (event.key === "Enter") close();
        return;
      }
      event.preventDefault();
      event.stopImmediatePropagation();
    },
    true,
  );

  document.addEventListener("input", (event) => {
    if (!event.target.matches?.("textarea[data-mention]")) return;
    enhance(event.target);
    update(event.target);
  });

  // Moving the caret never opens the list; it may close or refilter it.
  for (const type of ["click", "keyup"]) {
    document.addEventListener(type, (event) => {
      if (!open || event.target !== open.input) return;
      if (type === "keyup" && !["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      update(open.input);
    });
  }

  // A press on the list keeps focus in the field; the click then inserts.
  document.addEventListener("mousedown", (event) => {
    if (event.target.closest?.(".mention-list")) event.preventDefault();
  });
  document.addEventListener("click", (event) => {
    const option = event.target.closest?.(".mention-list [role=option]");
    if (option && open && open.list.contains(option)) choose(Number(option.dataset.index));
  });

  document.addEventListener("focusin", (event) => {
    if (event.target.matches?.("textarea[data-mention]")) enhance(event.target);
  });
  document.addEventListener("focusout", (event) => {
    if (!open || event.target !== open.input) return;
    setTimeout(() => {
      if (open && document.activeElement !== open.input) close();
    });
  });

  document.addEventListener("scroll", follow, { capture: true, passive: true });
  window.addEventListener("resize", follow);
  window.visualViewport?.addEventListener("resize", follow);
  window.visualViewport?.addEventListener("scroll", follow);

  document.body.addEventListener("htmx:load", (event) => {
    if (open && !open.input.isConnected) open = null;
    enhanceIn(event.detail.elt);
  });
  enhanceIn(document);

  return api;
});
