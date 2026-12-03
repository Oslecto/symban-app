// Quote a part of the card into the comment (K360.2, generalised in K392).
// A source is any element with `data-quote-source`; its `data-quote-origin`
// is the line the quote goes in under. The server renders them on the
// description ("In the description:") and on each comment, request and
// answer bubble of the activity ("In [Ana Lima's comment](/t/7/#entry-9):",
// tasks/_timeline.html); this script marks the Markdown file beside the
// card (tasks/beside.js) as one more, "In `plan.md`:". Each quote goes in at
// the comment box's caret as plain Markdown, what an agent reads back over
// MCP:
//
//   In `plan.md`:
//   > the excerpt, every line
//   >
//   > with "> "
//   (blank line, the caret here)
//
// - Mouse or touch: select text inside one source. From 1024px a floating
//   Quote button shows by the selection (Q does the same); under 1024px
//   "Quote selection" in a bar at the bottom, away from the phone's own
//   selection menu (the file's sheet has its own bar). A selection across
//   two sources offers nothing. Diagrams are left out of a text selection.
// - Keyboard: a `data-quote-region` is one Tab stop. "blocks" (the file's
//   content, the description): ↑ ↓ pick a block (paragraph, list item,
//   heading, diagram), Shift+↑ ↓ extends. "entries" (the activity): ↑ ↓
//   pick a bubble. Q or Enter quotes, Esc clears (then closes the file).
// - "Quote diagram" (on a diagram of the file under the pointer or with
//   focus), or a diagram picked with the keyboard, quotes its Mermaid
//   source as a fenced block inside the quote.
// - From 1024px focus goes to the comment box after a quote (option A,
//   the owner on request 435): it scrolls into view and washes for 900 ms.
//   Under it the person stays where they are to quote more: a short
//   "Quoted in your comment" toast; in the file, "Comment" counts the
//   quotes in the box.
// - K392.2 (the owner on request 435): a source may name its own box in
//   `data-quote-target`: the Waiting on you question quotes into that
//   request's reply note, "Quoted in your reply".
// - A live region says "Quoted in your comment." (or "reply").
// - The box gets an `input` event, like typing: the draft (K359,
//   js/drafts.js) keeps the quotes too.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.Quote = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // The text of the selection. Firefox answers "" for the Selection once
  // the comment box has had focus (as after a first quote), though its
  // range still holds the text (K386): then the range's text, which joins
  // blocks without the line breaks the Selection's own text keeps.
  function selectedText(selection, range) {
    return selection.toString() || range.toString();
  }

  // The origin line of a quote of the file `name`.
  function fileOrigin(name) {
    return name.includes("`") ? `In \`\` ${name} \`\`:` : `In \`${name}\`:`;
  }

  // The quote as Markdown: the origin line, then every line behind "> ".
  function quoted(origin, text) {
    const lines = text.replace(/\s+$/, "").split("\n");
    return [origin, ...lines.map((line) => (line.trim() ? `> ${line.trimEnd()}` : ">"))].join("\n");
  }

  // The origin lines in a comment: one per quote, of any source.
  const ORIGIN = /^In (?:`.*`|the description|\[.*\]\(\S*\)):$/gm;

  function countQuotes(text) {
    return text.match(ORIGIN)?.length ?? 0;
  }

  function sourceOf(node) {
    const element = node && (node.nodeType === 1 ? node : node.parentElement);
    return element?.closest("[data-quote-source]") ?? null;
  }

  // The one source a selection lies in, from its two ends; null when it
  // starts or ends outside every source, or spans two of them.
  function sharedSource(start, end) {
    const source = sourceOf(start);
    return source && source === sourceOf(end) ? source : null;
  }

  // The keyboard pick after an arrow (`step` -1 or 1) among `count` items:
  // { anchor, focus } indices, the range between them chosen. The first
  // arrow picks the first item, or the last (the newest entry) going up an
  // activity; Shift extends a range of blocks, never of entries.
  function pick(picked, step, extend, count, entries) {
    if (count === 0) return null;
    if (!picked) {
      const at = entries && step < 0 ? count - 1 : 0;
      return { anchor: at, focus: at };
    }
    const focus = Math.min(Math.max(picked.focus + step, 0), count - 1);
    return { anchor: extend && !entries ? picked.anchor : focus, focus };
  }

  // The box a quote of a source goes into, and what the toast and the live
  // region say: its own (`data-quote-target`), else the comment box.
  function landing(dataset) {
    if (dataset.quoteTarget) return { box: dataset.quoteTarget, words: "Quoted in your reply" };
    return { box: "#comment-form textarea", words: "Quoted in your comment" };
  }

  const api = { selectedText, fileOrigin, quoted, countQuotes, sharedSource, pick, landing };
  if (typeof document === "undefined") return api;

  const WIDE = window.matchMedia("(min-width: 1024px)");
  const REDUCED = window.matchMedia("(prefers-reduced-motion: reduce)");
  const TOAST_MS = 2000;
  const WASH_MS = 900;
  const PARTS = `
    <button type="button" class="quote-float" data-quote-float aria-label="Quote" title="Quote (Q)" hidden>Quote <kbd aria-hidden="true">Q</kbd></button>
    <p class="quote-toast" data-quote-toast aria-hidden="true" hidden>Quoted in your comment</p>
    <p class="sr-only" aria-live="polite" data-quote-live></p>`;
  const DIAGRAM = `<button type="button" class="quote-float" data-quote-diagram hidden>Quote diagram</button>`;
  const FOOT = `<span id="quote-hint">Select text, then <b>Quote</b> · or <kbd>↑</kbd><kbd>↓</kbd> to pick a block, <kbd>Shift</kbd> to extend, <kbd>Q</kbd> to quote</span>`;
  const BAR = `<span data-quote-hint>Select text to quote it</span><button type="button" data-quote-selection hidden>Quote selection</button>`;
  const CARD_BAR = `<div class="quote-card-bar" data-quote-bar hidden><button type="button" data-quote-selection>Quote selection</button></div>`;

  let selection = null; // { source, text } of the current selection in a source
  let picked = null; // keyboard: { region, anchor, focus }
  let toastTimer = 0;

  function card() {
    return document.querySelector("#task-modal[open]");
  }

  // The file beside the card, once set up for quoting. beside.js focuses
  // the file's title before it announces `beside:shown` (K393): until
  // setUp has added the buttons there is nothing to quote with.
  function paneOpen() {
    const pane = document.querySelector("#task-modal[open] [data-beside]");
    return pane && !pane.hidden && pane.querySelector("[data-quote-live]") ? pane : null;
  }

  // Where the buttons, toast and live region of the card's own sources live,
  // added to the dialog the first time they are needed.
  function cardHost(dialog) {
    let host = dialog.querySelector(":scope > [data-quote-card]");
    if (!host) {
      host = document.createElement("div");
      host.className = "quote-card";
      host.dataset.quoteCard = "";
      host.innerHTML = PARTS + CARD_BAR;
      dialog.append(host);
    }
    return host;
  }

  // The buttons of a source: the file's own, or the card's.
  function hostOf(source) {
    return source.closest("[data-beside]") ?? cardHost(source.closest("#task-modal"));
  }

  function hosts(dialog) {
    const pane = paneOpen();
    return pane ? [cardHost(dialog), pane] : [cardHost(dialog)];
  }

  function field(selector = landing({}).box) {
    return document.querySelector(`#task-modal ${selector}`);
  }

  function markdownOf(pane) {
    return pane.querySelector("[data-beside-body] .md");
  }

  function setUp(pane) {
    if (!pane.querySelector("[data-quote-live]")) {
      pane.insertAdjacentHTML("beforeend", PARTS + DIAGRAM);
      const foot = document.createElement("p");
      foot.className = "quote-foot";
      foot.innerHTML = FOOT;
      const bar = document.createElement("div");
      bar.className = "quote-bar";
      bar.innerHTML = BAR;
      pane.querySelector("[data-beside-body]").after(foot, bar);
      const badge = document.createElement("span");
      badge.className = "quote-count";
      badge.dataset.quoteCount = "";
      badge.hidden = true;
      pane.querySelector("[data-beside-back]").append(badge);
    }
    // The fragment's body is new on every file.
    const body = pane.querySelector("[data-preview-body]");
    const md = markdownOf(pane);
    if (body && md) {
      md.dataset.quoteSource = "";
      md.dataset.quoteOrigin = fileOrigin(pane.querySelector("[data-beside-title]").textContent);
      body.tabIndex = 0;
      body.dataset.quoteRegion = "blocks";
      body.setAttribute("role", "region");
      body.setAttribute("aria-label", "File content");
      body.setAttribute("aria-describedby", "quote-hint");
    }
    clearBlocks();
    selection = null;
    hideFloats(pane);
    count(pane);
  }

  function hideFloats(host) {
    host.querySelector("[data-quote-float]").hidden = true;
    const diagram = host.querySelector("[data-quote-diagram]");
    if (diagram) diagram.hidden = true;
    const bar = host.querySelector("[data-quote-bar]");
    if (bar) bar.hidden = true;
    const hint = host.querySelector("[data-quote-hint]");
    if (hint) {
      host.querySelector("[data-quote-selection]").hidden = true;
      hint.hidden = false;
    }
  }

  function count(pane) {
    const badge = pane.querySelector("[data-quote-count]");
    const quotes = countQuotes(field()?.value ?? "");
    badge.textContent = String(quotes);
    badge.hidden = quotes === 0;
  }

  // Where the person left the caret in the comment box. Read from the
  // box's own events, not at quote time: selecting text elsewhere while the
  // box still has focus moves the box's selection to its start in Chrome.
  const carets = new WeakMap();

  function remember(box) {
    carets.set(box, { start: box.selectionStart, end: box.selectionEnd, value: box.value });
  }

  function caretOf(box) {
    const kept = carets.get(box);
    // Changed by something we did not see (a draft restored): its end.
    if (!kept || kept.value !== box.value) return { start: box.value.length, end: box.value.length };
    return kept;
  }

  // Option A: the box comes into view with the caret in it, washed.
  function land(box) {
    box.focus({ preventScroll: true });
    box.scrollIntoView({ block: "center", behavior: REDUCED.matches ? "auto" : "smooth" });
    if (REDUCED.matches) return;
    const frame = box.closest(".comment-box") ?? box;
    frame.classList.remove("quote-wash");
    void frame.offsetWidth; // restarts the wash on a second quote
    frame.classList.add("quote-wash");
    setTimeout(() => frame.classList.remove("quote-wash"), WASH_MS);
  }

  function insert(source, text) {
    const into = landing(source.dataset);
    const box = field(into.box);
    if (!box || !text.trim()) return;
    const host = hostOf(source);
    const { start, end } = caretOf(box);
    const before = box.value.slice(0, start);
    // On its own paragraph, whatever comes before the caret.
    const lead = before === "" || before.endsWith("\n\n") ? "" : before.endsWith("\n") ? "\n" : "\n\n";
    box.setRangeText(`${lead}${quoted(source.dataset.quoteOrigin, text)}\n\n`, start, end, "end");
    remember(box);
    box.dispatchEvent(new Event("input", { bubbles: true }));
    window.getSelection()?.removeAllRanges();
    selection = null;
    clearBlocks();
    for (const each of hosts(source.closest("#task-modal"))) hideFloats(each);
    const pane = paneOpen();
    if (pane) count(pane);
    const live = host.querySelector("[data-quote-live]");
    live.textContent = "";
    requestAnimationFrame(() => (live.textContent = `${into.words}.`));
    if (WIDE.matches) {
      land(box);
    } else {
      const toast = host.querySelector("[data-quote-toast]");
      toast.textContent = into.words;
      toast.hidden = false;
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => (toast.hidden = true), TOAST_MS);
    }
  }

  // --- Selection --------------------------------------------------------

  // By the end of the selection, inside the box the button scrolls with.
  function place(button, rect) {
    button.hidden = false;
    const frame = button.offsetParent;
    if (!frame) return;
    const box = frame.getBoundingClientRect();
    const top = Math.max(rect.bottom - box.top + frame.scrollTop + 6, 60);
    const left = Math.min(rect.right - box.left - button.offsetWidth, box.width - button.offsetWidth - 8);
    button.style.top = `${top}px`;
    button.style.left = `${Math.max(left, 8)}px`;
  }

  function offer(host, range) {
    const has = Boolean(range);
    const float = host.querySelector("[data-quote-float]");
    const hint = host.querySelector("[data-quote-hint]");
    if (hint) {
      // The file's sheet keeps its bar, with the hint until there is text.
      host.querySelector("[data-quote-selection]").hidden = !has;
      hint.hidden = has;
    } else {
      host.querySelector("[data-quote-bar]").hidden = !has || WIDE.matches;
    }
    if (has && WIDE.matches) {
      const rects = range.getClientRects();
      place(float, rects[rects.length - 1] ?? range.getBoundingClientRect());
    } else {
      float.hidden = true;
    }
  }

  function refresh() {
    const dialog = card();
    if (!dialog) return;
    const current = window.getSelection();
    let range = null;
    selection = null;
    if (current && !current.isCollapsed && current.rangeCount) {
      range = current.getRangeAt(0);
      const source = sharedSource(range.startContainer, range.endContainer);
      const text = source && dialog.contains(source) ? selectedText(current, range) : "";
      if (text.trim()) selection = { source, text };
    }
    const host = selection && hostOf(selection.source);
    for (const each of hosts(dialog)) offer(each, each === host ? range : null);
  }

  document.addEventListener("selectionchange", refresh);

  // --- Diagrams of the file ---------------------------------------------

  function mermaid(figure) {
    return `\`\`\`mermaid\n${figure.dataset.source.replace(/\s+$/, "")}\n\`\`\``;
  }

  function offerDiagram(pane, figure) {
    const button = pane.querySelector("[data-quote-diagram]");
    if (!figure) {
      button.hidden = true;
      return;
    }
    button.dataset.for = String([...pane.querySelectorAll(".md-mermaid-figure")].indexOf(figure));
    const box = pane.getBoundingClientRect();
    const rect = figure.getBoundingClientRect();
    button.hidden = false;
    button.style.top = `${rect.top - box.top + 6}px`;
    button.style.left = `${rect.right - box.left - button.offsetWidth - 6}px`;
  }

  // --- Keyboard ---------------------------------------------------------

  function isEntries(region) {
    return region.dataset.quoteRegion === "entries";
  }

  function sourceIn(region) {
    return region.matches("[data-quote-source]") ? region : region.querySelector("[data-quote-source]");
  }

  // What ↑ ↓ walk: the bubbles shown (compact.js hides older ones), or the
  // blocks of the region's source, a list's items one by one.
  function items(region) {
    if (isEntries(region)) return [...region.querySelectorAll("[data-quote-source]")].filter((li) => !li.hidden);
    const source = sourceIn(region);
    if (!source) return [];
    // A source that wraps its Markdown (the Waiting on you question) walks it.
    const md = source.querySelector(":scope > .md") ?? source;
    return [...md.children].flatMap((child) =>
      child.matches("ul, ol") ? [...child.children].filter((item) => item.matches("li")) : [child],
    );
  }

  function clearBlocks() {
    picked = null;
    for (const block of document.querySelectorAll("[data-quote-block]")) block.removeAttribute("data-quote-block");
  }

  function showPicked() {
    const all = items(picked.region);
    const low = Math.min(picked.anchor, picked.focus);
    const high = Math.max(picked.anchor, picked.focus);
    all.forEach((item, index) => item.toggleAttribute("data-quote-block", index >= low && index <= high));
    all[picked.focus]?.scrollIntoView({ block: "nearest" });
  }

  function move(region, step, extend) {
    const from = picked && picked.region === region ? picked : null;
    if (!from) clearBlocks();
    const next = pick(from, step, extend, items(region).length, isEntries(region));
    if (!next) return;
    picked = { region, ...next };
    showPicked();
  }

  function textOf(block) {
    return block.matches(".md-mermaid-figure") ? mermaid(block) : block.innerText.trim();
  }

  // An entry quotes what its author wrote (and the options an answer
  // chose), not its name, time or the question an answer repeats.
  function quotePicked() {
    const region = picked.region;
    if (isEntries(region)) {
      const entry = items(region)[picked.focus];
      if (!entry) return;
      const parts = [...entry.querySelectorAll(":scope > .tl-bubble > .tl-choices, :scope > .tl-bubble > .tl-text")].map((part) => part.innerText.trim());
      insert(entry, parts.filter(Boolean).join("\n\n"));
    } else {
      const chosen = items(region).filter((block) => block.hasAttribute("data-quote-block"));
      insert(sourceIn(region), chosen.map(textOf).join("\n\n"));
    }
  }

  function onRegionKey(region, event) {
    const mine = picked && picked.region === region;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      move(region, event.key === "ArrowDown" ? 1 : -1, event.shiftKey);
    } else if (mine && event.key === "Escape") {
      // Keeps the card's dialog from closing (no `cancel`), or the file.
      event.preventDefault();
      clearBlocks();
    } else if (mine && (event.key === "Enter" || event.key === "q" || event.key === "Q")) {
      event.preventDefault();
      quotePicked();
    }
  }

  function typing(target) {
    return target.closest?.("input, textarea, select, [contenteditable]");
  }

  document.addEventListener("keydown", (event) => {
    if (!card() || event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.target.matches?.("[data-quote-region]")) onRegionKey(event.target, event);
    if (event.defaultPrevented || (event.key !== "q" && event.key !== "Q") || typing(event.target)) return;
    // Q with text selected in a source, wherever focus is but a field.
    if (selection) {
      event.preventDefault();
      insert(selection.source, selection.text);
    } else if (event.target.matches?.(".md-mermaid-figure") && sourceOf(event.target)) {
      event.preventDefault();
      insert(sourceOf(event.target), mermaid(event.target));
    }
  });

  // A pick lasts while its region has focus.
  document.addEventListener("focusout", (event) => {
    if (picked && event.target === picked.region) clearBlocks();
  });

  // --- Wiring -----------------------------------------------------------

  // Keeps the selection: a press on a floating button would collapse it.
  document.addEventListener("mousedown", (event) => {
    if (event.target.closest?.("[data-quote-float], [data-quote-selection]")) event.preventDefault();
  });

  document.addEventListener("click", (event) => {
    const button = event.target.closest?.("[data-quote-float], [data-quote-selection], [data-quote-diagram]");
    if (!button || !card()) return;
    if (button.hasAttribute("data-quote-diagram")) {
      const figure = paneOpen()?.querySelectorAll(".md-mermaid-figure")[Number(button.dataset.for)];
      if (figure && sourceOf(figure)) insert(sourceOf(figure), mermaid(figure));
    } else if (selection) {
      insert(selection.source, selection.text);
    }
  });

  for (const type of ["mouseover", "focusin"]) {
    document.addEventListener(type, (event) => {
      const pane = paneOpen();
      if (!pane || !pane.contains(event.target) || event.target.closest("[data-quote-diagram]")) return;
      offerDiagram(pane, event.target.closest(".md-mermaid-figure"));
    });
  }

  // The floating button follows the text when what holds it scrolls (the
  // card, or the file beside it): placed again on the next frame.
  let following = 0;
  document.addEventListener(
    "scroll",
    () => {
      if (!selection || following) return;
      following = requestAnimationFrame(() => {
        following = 0;
        refresh();
      });
    },
    true,
  );

  for (const type of ["input", "keyup", "mouseup", "focusout"]) {
    document.addEventListener(type, (event) => {
      if (event.target.matches?.("#task-modal textarea")) remember(event.target);
    });
  }

  document.addEventListener("input", (event) => {
    const pane = paneOpen();
    if (pane && event.target.matches?.("#comment-form textarea")) count(pane);
  });

  document.addEventListener("beside:shown", (event) => setUp(event.target));
  // A posted comment brings a fresh, empty box: the count follows it.
  document.body.addEventListener("htmx:load", () => {
    const pane = paneOpen();
    if (pane) count(pane);
  });

  return api;
});
