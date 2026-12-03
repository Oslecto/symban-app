// Attachment viewer (K308.2, option A of K308): an attachment's name or
// thumbnail in the task modal (a[data-preview-link], tasks/_attachments.html)
// links to its preview page, which is what opens without JS. With this
// script the same click opens a second <dialog> over the card instead, filled
// with the page's fragment (GET with HX-Request, the K308.1 view):
// - showModal() puts it in the top layer over #task-modal: the card behind is
//   inert. Tab and Shift+Tab cycle inside it (the explicit focus trap, as in
//   tasks/modal.js, whose own trap never acts while focus is in here).
// - Focus goes to the file's title (#preview-title, tabindex=-1), which names
//   the dialog. A persistent live region says "<name>, N of M" on each file.
// - ← and → go to the previous and next attachment (the fragment's own links,
//   so the order is the server's), except when focus is in something that
//   scrolls by itself (the <pre>, the CSV table), an iframe, or a <video> or
//   <audio> (K311), whose arrows seek.
// - Esc (the dialog's own cancel), Close and a click on the backdrop close
//   the viewer only; the card stays open. Focus goes back to the name of the
//   attachment last shown, so after → it lands on the new one. When the card
//   itself closes (Back, Forward), the viewer closes with it at once.
// - ← and → pressed while a file is still loading are queued, not dropped.
// - Motion: opening 200 ms (app.css, .attachment-viewer), closing 150 ms,
//   switching 150 ms (out to one side, in from the other). Under
//   prefers-reduced-motion nothing moves: the CSS animations are off and the
//   switch has no duration.
// - An uploaded image in the card's description or a comment (K369), a link
//   to the file itself, opens the same viewer on that file; ← and → go
//   through the card's attachments. Esc gives focus back to the image while
//   it still shows that file. Without JS, or with a modifier key, the link
//   opens the file in a new tab as before.
// - A fragment that does not load (network, 404 of a file removed meanwhile)
//   falls back to the link itself: the preview page, or its 404.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.AttachmentViewer = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // An uploaded image in a card's text (K369) links to the file itself,
  // `/files/<uuid>/<name>` (core/rich_text.py, ATTACHMENT_SRC): its preview
  // is that path plus "/preview" and its id the uuid, as in the rail.
  const FILE_PATH =
    /^\/files\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\/(?!\.+$)[^/?#\s\\]+$/;

  function previewOf(href) {
    const match = FILE_PATH.exec(href ?? "");
    return match ? { id: match[1], url: `${href}/preview` } : null;
  }

  const api = { previewOf };
  if (typeof document === "undefined") return api;

  const FOCUSABLE =
    'a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"]), iframe, video[controls], audio[controls]';
  // Focus inside these takes the arrow keys (scrolls, or seeks a player):
  // they are not ours.
  const SCROLLS_ITSELF = "pre, [role=region], iframe, video, audio, input, textarea, select";
  const SWITCH_MS = 75; // each half of the 150 ms switch
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

  let dialog = null;
  let shownId = "";
  let opener = null; // an image in the card's text that opened the viewer (K369)
  let request = null;
  let closing = false;
  let switching = false;
  let queued = 0; // ← and → pressed while a file is on its way: +1 next, -1 previous

  function content() {
    return dialog.querySelector("[data-viewer-content]");
  }

  function build() {
    dialog = document.createElement("dialog");
    dialog.id = "attachment-viewer";
    dialog.className = "attachment-viewer";
    dialog.dataset.attachmentViewer = "";
    dialog.setAttribute("aria-labelledby", "preview-title");
    const body = document.createElement("div");
    body.className = "attachment-viewer-content";
    body.dataset.viewerContent = "";
    const status = document.createElement("p");
    status.className = "sr-only";
    status.setAttribute("aria-live", "polite");
    status.dataset.viewerStatus = "";
    dialog.append(body, status);
    document.body.append(dialog);
    dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      close();
    });
    dialog.addEventListener("close", onClosed);
    dialog.addEventListener("click", (event) => {
      // The content fills the dialog: a click on the dialog itself is the backdrop.
      if (event.target === dialog || event.target.closest("[data-viewer-close]")) close();
    });
    dialog.addEventListener("keydown", onKey);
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

  function show(html, id) {
    // The fragment is the server's own HTML (escaped and sanitized there).
    content().innerHTML = html;
    window.drawDiagrams?.(content()); // K356: set by fetch, not htmx
    shownId = id;
    const title = dialog.querySelector("#preview-title");
    const count = dialog.querySelector("[data-attachment-preview] [aria-live]");
    dialog.querySelector("[data-viewer-status]").textContent =
      `${title?.textContent ?? ""}, ${count?.textContent ?? ""}`;
    title?.focus();
  }

  async function load(url) {
    try {
      return await fetchFragment(url);
    } catch (error) {
      if (error.name !== "AbortError") window.location.assign(url);
      return null;
    }
  }

  async function open(url, id, from = null) {
    const html = await load(url);
    if (html === null) return;
    if (!dialog) build();
    if (!dialog.open) dialog.showModal();
    opener = from;
    show(html, id);
  }

  function slide(element, from, to) {
    const duration = reducedMotion.matches ? 0 : SWITCH_MS;
    const frames = [
      { opacity: from === 0 ? 1 : 0, transform: `translateX(${from}px)` },
      { opacity: to === 0 ? 1 : 0, transform: `translateX(${to}px)` },
    ];
    return element.animate(frames, { duration, easing: "cubic-bezier(.2,.8,.2,1)" }).finished;
  }

  // One file after another: false when there was none that way or it did
  // not load.
  async function step(direction) {
    const link = dialog.querySelector(`[data-preview-nav="${direction}"]`);
    if (!link) return false;
    const html = await load(link.getAttribute("href"));
    if (html === null || !dialog.open) return false;
    const side = direction === "next" ? -12 : 12;
    await slide(content(), 0, side);
    show(html, link.dataset.previewLink);
    await slide(content(), -side, 0);
    return true;
  }

  // Presses that come while a file is on its way are queued, so → → → from
  // the first file ends on the fourth (K308.2 review), never dropped.
  async function go(direction) {
    if (switching) {
      queued += direction === "next" ? 1 : -1;
      return;
    }
    switching = true;
    try {
      let moved = await step(direction);
      while (moved && queued !== 0) {
        const next = queued > 0 ? "next" : "previous";
        queued -= Math.sign(queued);
        moved = await step(next);
      }
    } finally {
      switching = false;
      queued = 0;
    }
  }

  async function close() {
    if (!dialog?.open || closing) return;
    closing = true;
    dialog.classList.add("is-closing");
    // The 150 ms exit (app.css); none under reduced motion.
    const running = dialog.getAnimations({ subtree: true });
    await Promise.allSettled(running.map((animation) => animation.finished));
    dialog.close();
  }

  function onClosed() {
    closing = false;
    queued = 0;
    request?.abort();
    dialog.classList.remove("is-closing");
    content().replaceChildren();
    dialog.querySelector("[data-viewer-status]").textContent = "";
    // Only into an open card: when the card closed under the viewer, its
    // links are gone and tasks/modal.js gives focus back to the board.
    // Back to the image that opened it while it still shows that file;
    // after ← or →, to the name of the file shown.
    const image = opener?.closest("#task-modal[open]") ? opener : null;
    const shown = previewOf(image?.getAttribute("href"))?.id === shownId ? image : null;
    opener = null;
    const name =
      shown ??
      document.querySelector(`#task-modal[open] a[data-preview-link="${shownId}"]:not([aria-hidden])`);
    name?.focus();
  }

  // The title counts as a stop: focus starts there, and Shift+Tab from it
  // must wrap, as it comes before every button (K387).
  function trapTab(event) {
    const items = [...dialog.querySelectorAll(`${FOCUSABLE}, #preview-title`)].filter((item) =>
      item.checkVisibility(),
    );
    if (items.length === 0) return;
    const first = items[0];
    const last = items[items.length - 1];
    const active = document.activeElement;
    const outside = !dialog.contains(active) || active === dialog;
    if (event.shiftKey && (active === first || outside)) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && (active === last || outside)) {
      event.preventDefault();
      first.focus();
    }
  }

  function onKey(event) {
    if (event.key === "Tab") {
      trapTab(event);
      return;
    }
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    if (event.target.closest?.(SCROLLS_ITSELF)) return;
    event.preventDefault();
    go(event.key === "ArrowRight" ? "next" : "previous");
  }

  // The card closing under the viewer (Back, Forward, the board's live swap)
  // takes the viewer with it at once: no exit motion, no focus to restore.
  // `close` does not bubble, hence the capture phase.
  document.addEventListener(
    "close",
    (event) => {
      if (event.target.id === "task-modal" && dialog?.open) dialog.close();
    },
    true,
  );

  // An uploaded image in the card's description or a comment (K369): the
  // link wraps the <img>; an outside image is a text link and never matches.
  function imageIn(target) {
    const link = target.closest?.("#task-modal .md a[href]");
    const preview = link?.querySelector("img") ? previewOf(link.getAttribute("href")) : null;
    return preview && { link, preview };
  }

  document.addEventListener("click", (event) => {
    // A new tab or window (modifier keys, middle click) keeps the page.
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const image = imageIn(event.target);
    if (image) {
      event.preventDefault();
      open(image.preview.url, image.preview.id, image.link);
      return;
    }
    const link = event.target.closest?.("a[data-preview-link]");
    if (!link) return;
    if (dialog?.contains(link)) {
      event.preventDefault();
      go(link.dataset.previewNav);
    } else if (link.closest("#task-modal") && !link.hasAttribute("data-open-beside")) {
      // A .md opens beside the card instead (tasks/beside.js, K360.1).
      event.preventDefault();
      open(link.getAttribute("href"), link.dataset.previewLink);
    }
  });

  return api;
});
