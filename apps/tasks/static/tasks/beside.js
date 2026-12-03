// A Markdown attachment beside the card (K360.1, option A of K360). A .md
// in the card's Attachments (a[data-open-beside], tasks/_attachments.html)
// links to its preview page, which is what opens without JS. With this
// script the same click shows the file inside the card's own dialog, so the
// card stays usable (no second modal, nothing inert) and the comment box
// can be written while the file is open:
// - From 1024px (`is-beside`, app.css): the dialog fills the window; the
//   card on the left, its comment box pinned under it (the same
//   #comment-form element, moved: what is typed and the caret stay), the
//   file on the right with its own scroll. The details rail hides and the
//   Attachments come under the description.
// - Under 1024px (`is-sheet`): the file is a sheet over the card. "Comment"
//   closes it and puts focus back in the comment box, caret where it was.
// - The pane's header: the file's name alone on one line, then "‹ N of M ›"
//   among the .md files only (K387), Expand (the file takes the dialog, the comment box floats over it with
//   "Show conversation") and Close. Esc closes the file, not the card.
// - Expanded, the floating box opens open, with Minimize (K390, option C as
//   the owner adjusted it on request 429): it folds into a "Comment" button (a
//   dot while a draft waits); the button, C away from a field, or a quote
//   opens it again, the draft as it was. Esc inside the open box minimizes
//   it; Esc elsewhere still closes the file. Each file opens with the box
//   open: minimized is never kept. The file's scroll ends a box's height
//   lower (--composer-h, measured here), so its last line clears the box.
// - Focus goes to the file's name on open and back to the attachment's name
//   on close. Crossing 1024px while open switches between the two layouts.
//   While the sheet is up the card under it is inert: Tab stays in the sheet.
// - The body is the preview fragment's (GET with HX-Request, K308.1): the
//   server's own sanitized HTML. Mermaid blocks are drawn (K356).
// - A fragment that does not load falls back to the link (the preview page).
// - Motion: the pane comes in 240 ms from the right, the sheet 260 ms from
//   below (app.css); nothing moves under prefers-reduced-motion.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.Beside = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // What a key does to the comment box floating over the expanded file
  // (K390): Esc from inside the open box minimizes it to "Comment"; C, away
  // from any field and without a modifier, opens it again. Otherwise null:
  // the key keeps its usual job (Esc closes the file).
  function composerKey(key, { expanded, minimized, inComposer, typing, modified }) {
    if (!expanded) return null;
    if (key === "Escape" && !minimized && inComposer) return "minimize";
    if ((key === "c" || key === "C") && minimized && !typing && !modified) return "open";
    return null;
  }

  const api = { composerKey };
  if (typeof document === "undefined") return api;

  const WIDE = window.matchMedia("(min-width: 1024px)");
  const LINKS = "#attachments a[data-open-beside]:not([aria-hidden])";
  const CHEVRON = (d) =>
    `<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${d}"/></svg>`;
  const LEFT = CHEVRON("M10 3 5 8l5 5");
  const RIGHT = CHEVRON("m6 3 5 5-5 5");
  const EXPAND = CHEVRON("M9.5 2.5h4v4M6.5 13.5h-4v-4M13.5 2.5 9 7M2.5 13.5 7 9");
  const CROSS = CHEVRON("M4 4l8 8M12 4l-8 8");
  // Fixed markup only: the file's name is set as text.
  const PANE = `
    <header class="beside-head">
      <button type="button" class="beside-back" data-beside-back>${LEFT}Comment</button>
      <div class="beside-name">
        <h2 id="beside-title" tabindex="-1" data-beside-title></h2>
      </div>
      <button type="button" class="preview-btn" data-beside-step="previous" aria-label="Previous Markdown file" title="Previous file">${LEFT}</button>
      <span class="beside-pos" data-beside-pos></span>
      <button type="button" class="preview-btn" data-beside-step="next" aria-label="Next Markdown file" title="Next file">${RIGHT}</button>
      <button type="button" class="preview-btn beside-expand" data-beside-expand aria-pressed="false" aria-label="Expand" title="Expand">${EXPAND}</button>
      <button type="button" class="preview-btn" data-beside-close aria-label="Close file" title="Close file (Esc)">${CROSS}</button>
    </header>
    <div class="beside-body" data-beside-body></div>`;
  const FLOAT_TOP = `<span>Your comment</span><span class="beside-float-acts"><button type="button" data-beside-minimize title="Minimize (Esc)">Minimize</button><button type="button" data-beside-show>Show conversation</button></span>`;
  const BUBBLE = `<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" aria-hidden="true"><path d="M2.5 3.5h11v7h-6l-3 2.5v-2.5h-2z"/></svg>`;
  // The minimized box (K390): a dot while a draft waits in it.
  const PILL = `${BUBBLE}Comment<span class="beside-pill-dot" data-beside-dot hidden><span class="sr-only">(draft)</span></span><kbd aria-hidden="true">C</kbd>`;

  let request = null;

  function cardDialog() {
    const dialog = document.getElementById("task-modal");
    return dialog?.open ? dialog : null;
  }

  function paneOf(dialog) {
    return dialog.querySelector("[data-beside]");
  }

  function isOpen(dialog) {
    const pane = paneOf(dialog);
    return Boolean(pane && !pane.hidden);
  }

  // The comment box's two places: its own, under the timeline, and the slot
  // pinned under the card while the file is beside it.
  function slotOf(dialog) {
    return dialog.querySelector("[data-beside-composer]");
  }

  function build(dialog) {
    const slot = document.createElement("div");
    slot.className = "beside-composer";
    slot.dataset.besideComposer = "";
    const top = document.createElement("p");
    top.className = "beside-float-top";
    top.innerHTML = FLOAT_TOP;
    const pill = document.createElement("button");
    pill.type = "button";
    pill.className = "beside-pill";
    pill.dataset.besideComment = "";
    pill.title = "Comment (C)";
    pill.innerHTML = PILL;
    slot.append(top, pill);
    // The file's scroll ends this much lower while expanded (app.css), so
    // its last line clears the box however tall the box grows.
    new ResizeObserver(() => {
      dialog.style.setProperty("--composer-h", `${slot.offsetHeight}px`);
    }).observe(slot);
    const pane = document.createElement("section");
    pane.className = "beside";
    pane.dataset.beside = "";
    pane.hidden = true;
    pane.setAttribute("aria-labelledby", "beside-title");
    pane.innerHTML = PANE;
    // Before the pane: Tab goes card, comment box, then file.
    dialog.append(slot, pane);
    return pane;
  }

  async function fetchFragment(url) {
    request?.abort();
    request = new AbortController();
    const answer = await fetch(url, {
      headers: { "HX-Request": "true" },
      credentials: "same-origin",
      signal: request.signal,
    });
    if (!answer.ok) throw new Error(`Preview answered ${answer.status}`);
    return answer.text();
  }

  function moveComment(dialog, place) {
    const form = dialog.querySelector("#comment-form");
    if (!form || form.parentElement === place) return;
    const field = form.querySelector("textarea");
    const focused = field && document.activeElement === field;
    const start = field?.selectionStart;
    const end = field?.selectionEnd;
    place.append(form);
    if (focused) {
      field.focus();
      field.setSelectionRange(start, end);
    }
  }

  // What the sheet covers: inert while it is up, so Tab never lands on a
  // control hidden under it (WCAG 2.4.11). Beside the file nothing is: using
  // the card next to it is the point.
  function cover(dialog, on) {
    for (const part of dialog.querySelectorAll(
      ":scope > .task-modal-bar, :scope > [data-modal-body], :scope > [data-beside-composer]",
    )) {
      part.inert = on;
    }
  }

  // The layout for the window's width; called on open and when it crosses
  // 1024px.
  function lay(dialog) {
    const wide = WIDE.matches;
    dialog.classList.toggle("is-beside", wide);
    dialog.classList.toggle("is-sheet", !wide);
    cover(dialog, !wide);
    if (!wide) expand(dialog, false);
    moveComment(dialog, wide ? slotOf(dialog) : dialog.querySelector("[data-comment-home]"));
  }

  function markShown(dialog) {
    const id = paneOf(dialog)?.dataset.attachment;
    for (const link of dialog.querySelectorAll("#attachments a[data-open-beside]")) {
      if (isOpen(dialog) && link.dataset.previewLink === id) link.setAttribute("aria-current", "true");
      else link.removeAttribute("aria-current");
    }
  }

  function show(dialog, html, link) {
    const pane = paneOf(dialog) ?? build(dialog);
    const fragment = document.createElement("template");
    // The fragment is the server's own HTML (escaped and sanitized there).
    fragment.innerHTML = html;
    const body = fragment.content.querySelector("[data-preview-body]");
    const title = fragment.content.querySelector("#preview-title");
    pane.querySelector("[data-beside-title]").textContent = title?.textContent ?? "";
    pane.querySelector("[data-beside-body]").replaceChildren(...(body ? [body] : []));
    if (body) window.drawDiagrams?.(body); // K356: set by fetch, not htmx
    pane.dataset.attachment = link.dataset.previewLink;
    const links = [...dialog.querySelectorAll(LINKS)];
    const index = links.findIndex((each) => each.dataset.previewLink === link.dataset.previewLink);
    pane.querySelector("[data-beside-pos]").textContent = `${index + 1} of ${links.length}`;
    pane.querySelector('[data-beside-step="previous"]').disabled = index <= 0;
    pane.querySelector('[data-beside-step="next"]').disabled = index < 0 || index >= links.length - 1;
    pane.hidden = false;
    minimize(dialog, false);
    lay(dialog);
    markShown(dialog);
    pane.querySelector("[data-beside-title]").focus();
    // tasks/quote.js (K360.2) sets up quoting on each file shown.
    pane.dispatchEvent(new CustomEvent("beside:shown", { bubbles: true }));
  }

  async function open(link) {
    const dialog = link.closest("#task-modal");
    let html;
    try {
      html = await fetchFragment(link.getAttribute("href"));
    } catch (error) {
      if (error.name !== "AbortError") window.location.assign(link.getAttribute("href"));
      return;
    }
    if (dialog?.open) show(dialog, html, link);
  }

  function step(dialog, direction) {
    const links = [...dialog.querySelectorAll(LINKS)];
    const index = links.findIndex(
      (each) => each.dataset.previewLink === paneOf(dialog).dataset.attachment,
    );
    const next = links[direction === "next" ? index + 1 : index - 1];
    if (index >= 0 && next) open(next);
  }

  function expand(dialog, on) {
    minimize(dialog, false);
    dialog.classList.toggle("is-expanded", on);
    paneOf(dialog)?.querySelector("[data-beside-expand]")?.setAttribute("aria-pressed", String(on));
  }

  function commentField(dialog) {
    return dialog.querySelector("#comment-form textarea");
  }

  function isMinimized(dialog) {
    return Boolean(slotOf(dialog)?.classList.contains("is-min"));
  }

  // Minimized is never kept: each file opens with the box open (K390).
  function minimize(dialog, on) {
    const slot = slotOf(dialog);
    if (!slot) return;
    slot.classList.toggle("is-min", on);
    slot.querySelector("[data-beside-dot]").hidden = !(on && commentField(dialog)?.value.trim());
  }

  function minimizeAndFocus(dialog) {
    minimize(dialog, true);
    slotOf(dialog).querySelector("[data-beside-comment]").focus();
  }

  function openAndFocus(dialog) {
    minimize(dialog, false);
    commentField(dialog)?.focus();
  }

  function keyState(dialog, event) {
    return {
      expanded: dialog.classList.contains("is-expanded"),
      minimized: isMinimized(dialog),
      inComposer: Boolean(slotOf(dialog)?.contains(event.target)),
      typing: Boolean(event.target.closest?.("input, textarea, select, [contenteditable]")),
      modified: Boolean(event.altKey || event.ctrlKey || event.metaKey),
    };
  }

  // Closes the file; focus goes to `then`: the attachment's name, or the
  // comment box ("Comment" on the sheet).
  function close(dialog, then = "attachment") {
    const pane = paneOf(dialog);
    if (!pane || pane.hidden) return;
    request?.abort();
    const id = pane.dataset.attachment;
    pane.hidden = true;
    expand(dialog, false);
    dialog.classList.remove("is-beside", "is-sheet");
    cover(dialog, false);
    moveComment(dialog, dialog.querySelector("[data-comment-home]"));
    markShown(dialog);
    if (then === "comment") {
      const field = commentField(dialog);
      field?.focus();
      field?.scrollIntoView({ block: "nearest" });
    } else {
      dialog.querySelector(`${LINKS}[data-preview-link="${id}"]`)?.focus();
    }
  }

  document.addEventListener("click", (event) => {
    const dialog = cardDialog();
    if (!dialog) return;
    const link = event.target.closest?.("#task-modal a[data-open-beside]");
    if (link) {
      // A new tab or window (modifier keys, middle click) keeps the page.
      if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      open(link);
      return;
    }
    const control = event.target.closest?.(
      "[data-beside-step], [data-beside-expand], [data-beside-close], [data-beside-back], [data-beside-show], [data-beside-minimize], [data-beside-comment]",
    );
    if (!control || !dialog.contains(control)) return;
    if (control.dataset.besideStep) step(dialog, control.dataset.besideStep);
    else if (control.hasAttribute("data-beside-expand")) {
      expand(dialog, !dialog.classList.contains("is-expanded"));
    } else if (control.hasAttribute("data-beside-minimize")) minimizeAndFocus(dialog);
    else if (control.hasAttribute("data-beside-comment")) openAndFocus(dialog);
    else if (control.hasAttribute("data-beside-show")) {
      expand(dialog, false);
      commentField(dialog)?.focus();
    } else if (control.hasAttribute("data-beside-back")) close(dialog, "comment");
    else close(dialog);
  });

  // Esc (the card dialog's own `cancel`) closes the file first. `cancel`
  // does not bubble, hence the capture phase.
  document.addEventListener(
    "cancel",
    (event) => {
      if (event.target.id !== "task-modal" || !isOpen(event.target)) return;
      event.preventDefault();
      close(event.target);
    },
    true,
  );

  // Esc inside the open box minimizes it, C opens it again. Esc is taken on
  // keydown, not on the dialog's `cancel`: Chrome lets a page hold back
  // `cancel` only once per user activation, so the next Esc would close the
  // whole card. The @-mention list (tasks/mentions.js, capture) keeps its
  // own Esc. A quote (tasks/quote.js) or a restored draft writes into the
  // box with an `input` event: it opens to show what went in.
  document.addEventListener("keydown", (event) => {
    const dialog = cardDialog();
    if (!dialog || event.defaultPrevented || event.isComposing || !isOpen(dialog)) return;
    const action = composerKey(event.key, keyState(dialog, event));
    if (!action) return;
    event.preventDefault();
    if (action === "minimize") minimizeAndFocus(dialog);
    else openAndFocus(dialog);
  });

  document.addEventListener("input", (event) => {
    const dialog = cardDialog();
    if (dialog && isMinimized(dialog) && slotOf(dialog).contains(event.target)) minimize(dialog, false);
  });

  WIDE.addEventListener("change", () => {
    const dialog = cardDialog();
    if (dialog && isOpen(dialog)) lay(dialog);
  });

  // A live swap of the Attachments (tasks/live.js) draws the rows again:
  // mark the one shown beside.
  document.body.addEventListener("htmx:load", () => {
    const dialog = cardDialog();
    if (dialog && isOpen(dialog)) markShown(dialog);
  });

  return api;
});
