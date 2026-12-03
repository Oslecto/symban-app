// The task modal's attachments (K85.3, tasks/_attachments.html).
//
// - "+ Attach file" opens the picker; the chosen files upload one at a time,
//   each through the same POST the no-JS form makes, so the server answers
//   with the Attachments block (and the timeline out of band), which
//   htmx.swap puts in place. The Upload button is for no-JS only.
// - Files dropped anywhere on the open modal upload the same way. While
//   files are dragged over it the dialog gets .attachments-drop (a dashed
//   --accent outline, core/static/css/app.css).
// - Each file gets a row in #attachment-uploads, "Uploading…", removed when
//   its file is attached. A refused file keeps its row, turned into a
//   role=alert with the reason: over 10 MB is refused here, without sending
//   it; the server's refusal (type, size, not configured) is moved from the
//   answer to the row; a failed request (network down) says so.
// - "Copy link" in the ⋯ menu copies the download URL and says so in the
//   modal's live region.
// - Images pasted or dropped on a textarea[data-image-upload] (the
//   description and the comment box, K91.3) upload the same way and their
//   Markdown goes where the cursor was: a marker "![Uploading name…]()"
//   first, replaced by the row's data-markdown (the answer's
//   X-Attachment-Id says which row). A paste with text in it stays a
//   native paste. On a refusal the marker leaves and the reason goes to the
//   textarea's [data-upload-alert]. Without storage (no form[data-attach-
//   form]) nothing is sent and that alert says so. While a textarea has
//   uploads out, its form's submit (Save, Post, Ctrl+Enter, leaving the
//   field) waits and is sent when the last one ends, so the marker is never
//   saved; its submit button reads "Uploading…".
// A block with const functions only: classic scripts share one global
// scope, and a function declaration in a block still leaks into it.
(function () {
  "use strict";
  const SECTION = "#attachments";

  const dialog = () => {
    return document.getElementById("task-modal");
  };

  const csrfToken = (section) => {
    return section.querySelector("input[name=csrfmiddlewaretoken]")?.value ?? "";
  };

  const uploadRow = (name) => {
    const row = document.createElement("li");
    row.className =
      "rounded-[10px] border border-border bg-surface px-2 py-1.5 text-[12.5px] text-text-2 [overflow-wrap:anywhere]";
    row.textContent = `${name} · Uploading…`;
    document.getElementById("attachment-uploads")?.append(row);
    return row;
  };

  const failRow = (row, message) => {
    row.className =
      "rounded-[10px] border border-err bg-err-soft px-2 py-1.5 text-[12.5px] font-medium text-err [overflow-wrap:anywhere]";
    row.setAttribute("role", "alert");
    row.textContent = message;
  };

  const attachForm = () => {
    return document.querySelector(`${SECTION} form[data-attach-form]`);
  };

  // One file through the attachments POST: { markdown } of the new
  // attachment, or { error } saying why not. The block is swapped in either
  // case the server answered with it.
  const send = async (file) => {
    const section = document.querySelector(SECTION);
    const form = attachForm();
    const max = Number(section.dataset.maxBytes);
    if (max && file.size > max) {
      return { error: `${file.name}: File too large (max ${Math.round(max / 1048576)} MB).` };
    }
    const body = new FormData();
    body.append("csrfmiddlewaretoken", csrfToken(section));
    body.append("file", file);
    let response;
    try {
      response = await fetch(form.action, { method: "POST", body, headers: { "HX-Request": "true" } });
    } catch (error) {
      console.error(error);
      return { error: `${file.name}: the upload failed. Check your connection and try again.` };
    }
    const html = await response.text();
    const answer = new DOMParser().parseFromString(html, "text/html");
    if (!answer.getElementById("attachments")) {
      return { error: `${file.name}: the upload failed (${response.status}).` };
    }
    // The refusal stays on the file's own row: the block itself is swapped
    // again by live.js when the board changes, which would drop it there.
    const refusal = answer.querySelector("[data-attachment-error]");
    refusal?.remove();
    const id = response.headers.get("X-Attachment-Id") ?? "";
    const row = id && answer.querySelector(`[data-attachment="${CSS.escape(id)}"]`);
    // The modal may have been closed meanwhile: nothing left to swap.
    if (document.querySelector(SECTION)) {
      htmx.swap(SECTION, answer.body.innerHTML, { swapStyle: "outerHTML" });
    }
    if (refusal) return { error: refusal.textContent.trim() };
    return { markdown: row?.dataset.markdown ?? "" };
  };

  // `inline`: the textarea says what went wrong, not the row.
  const uploadOne = async (file, { inline = false } = {}) => {
    if (!attachForm()) return { error: NOT_CONFIGURED };
    const row = uploadRow(file.name);
    const result = await send(file);
    if (result.error && !inline) failRow(row, result.error);
    else row.remove();
    return result;
  };

  const uploadAll = async (files) => {
    for (const file of files) await uploadOne(file);
  };

  document.addEventListener("change", (event) => {
    const input = event.target.closest?.("input[data-attach-input]");
    if (!input) return;
    const files = [...input.files];
    input.value = "";
    uploadAll(files);
  });

  // With JS the picker uploads at once: the no-JS button is not needed.
  const hideSubmit = (root) => {
    root.querySelectorAll?.("[data-attach-submit]").forEach((button) => (button.hidden = true));
  };
  document.addEventListener("DOMContentLoaded", () => hideSubmit(document));
  document.body?.addEventListener("htmx:load", (event) => hideSubmit(event.detail.elt));

  const carriesFiles = (event) => {
    return [...(event.dataTransfer?.types ?? [])].includes("Files");
  };

  let dragDepth = 0;

  document.addEventListener("dragenter", (event) => {
    const modal = dialog();
    if (!modal?.open || !carriesFiles(event) || !modal.contains(event.target)) return;
    if (!document.querySelector(`${SECTION} form[data-attach-form]`)) return;
    dragDepth += 1;
    modal.classList.add("attachments-drop");
  });

  document.addEventListener("dragleave", (event) => {
    const modal = dialog();
    if (!modal?.classList.contains("attachments-drop") || !modal.contains(event.target)) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) modal.classList.remove("attachments-drop");
  });

  const imageBox = (event) => {
    return event.target.closest?.(INLINE) ?? null;
  };

  const markDropTarget = (box) => {
    for (const other of document.querySelectorAll(".image-drop")) {
      if (other !== box) other.classList.remove("image-drop");
    }
    box?.classList.add("image-drop");
  };

  document.addEventListener("dragover", (event) => {
    const box = carriesFiles(event) ? imageBox(event) : null;
    markDropTarget(box);
    // Without this the browser opens the dropped file in the tab (or, on a
    // textarea, types its path).
    if (box || dialog()?.classList.contains("attachments-drop")) event.preventDefault();
  });

  // One handler for every drop, so a file is never uploaded twice: images
  // dropped on a textarea[data-image-upload] go in its text, the rest to the
  // rail.
  document.addEventListener("drop", (event) => {
    const modal = dialog();
    const box = carriesFiles(event) ? imageBox(event) : null;
    if (!box && !modal?.classList.contains("attachments-drop")) return;
    event.preventDefault();
    dragDepth = 0;
    modal?.classList.remove("attachments-drop");
    markDropTarget(null);
    const files = [...event.dataTransfer.files];
    if (!box) {
      uploadAll(files);
      return;
    }
    insertImages(box, files.filter(isImage));
    uploadAll(files.filter((file) => !isImage(file)));
  });

  document.addEventListener("dragleave", (event) => {
    if (event.target.matches?.(".image-drop")) event.target.classList.remove("image-drop");
  });

  document.addEventListener("paste", (event) => {
    const box = imageBox(event);
    const data = event.clipboardData;
    if (!box || !data || data.types.includes("text/plain")) return;
    const images = [...data.files].filter(isImage);
    if (!images.length) return;
    event.preventDefault();
    insertImages(box, images.map(pastedName));
  });

  // --- Images in the text (K91.3) -------------------------------------------
  const INLINE = "textarea[data-image-upload]";
  const NOT_CONFIGURED = "Attachments are not configured on this server, so images can't be added.";
  const UPLOADING = "Uploading…";
  // As the inline edit's hx-request timeout (K89.3).
  const SAVE_TIMEOUT_MS = 10000;
  // The textareas with uploads out: the markers in flight of each.
  const inFlight = new Map();

  const isImage = (file) => {
    return file.type.startsWith("image/");
  };

  const two = (n) => {
    return String(n).padStart(2, "0");
  };

  // A screenshot pasted from the clipboard is "image.png" everywhere: give it
  // a name a reader can tell apart, pasted-YYYYMMDD-HHMMSS.png.
  const pastedName = (file) => {
    if (!/^image\.\w+$/.test(file.name)) return file;
    const d = new Date();
    const stamp =
      `${d.getFullYear()}${two(d.getMonth() + 1)}${two(d.getDate())}-` +
      `${two(d.getHours())}${two(d.getMinutes())}${two(d.getSeconds())}`;
    const extension = file.name.split(".").pop();
    return new File([file], `pasted-${stamp}.${extension}`, { type: file.type });
  };

  // Found from the box, not by id: it may be off the page (modal closed).
  const alertOf = (box) => {
    // The description's sits after its form, in its field; the comment's in its form.
    return (box.closest("[data-field]") ?? box.form).querySelector("[data-upload-alert]");
  };

  const say = (message) => {
    const status = document.getElementById("task-modal-status");
    if (status) status.textContent = message;
  };

  // A marker no other upload in flight on this box uses, nor the text.
  const markerFor = (box, name) => {
    const taken = inFlight.get(box) ?? new Set();
    let marker = `![Uploading ${name}…]()`;
    for (let n = 2; taken.has(marker) || box.value.includes(marker); n += 1) {
      marker = `![Uploading ${name} (${n})…]()`;
    }
    return marker;
  };

  // Replace the marker's first occurrence; false when it was deleted.
  const replaceMarker = (box, marker, text) => {
    const at = box.value.indexOf(marker);
    if (at < 0) return false;
    box.setRangeText(text, at, at + marker.length, "preserve");
    box.dispatchEvent(new Event("input", { bubbles: true }));
    return true;
  };

  // The description's Save ([data-saving-label]) or the comment's Post
  // ([data-send-button], K164's sending state).
  const submitButton = (form) => {
    return form?.querySelector("[data-saving-label], [data-send-button]");
  };

  // Save/Post read "Uploading…" while the box has uploads out; a submit
  // meanwhile is held (see the submit listener) and sent once they end.
  const setUploading = (box, on) => {
    const form = box.form;
    const button = submitButton(form);
    if (!button) return;
    if (on && button.dataset.uploadIdleText === undefined) {
      button.dataset.uploadIdleText = button.textContent;
      button.textContent = UPLOADING;
      button.setAttribute("aria-disabled", "true");
    } else if (!on && button.dataset.uploadIdleText !== undefined) {
      button.textContent = button.dataset.uploadIdleText;
      delete button.dataset.uploadIdleText;
      button.removeAttribute("aria-disabled");
    }
  };

  const uploadInto = async (box, file) => {
    const marker = markerFor(box, file.name);
    const markers = inFlight.get(box) ?? new Set();
    markers.add(marker);
    inFlight.set(box, markers);
    setUploading(box, true);
    box.setRangeText(marker, box.selectionStart, box.selectionEnd, "end");
    box.dispatchEvent(new Event("input", { bubbles: true }));
    say(`Uploading ${file.name}…`);
    try {
      const result = await uploadOne(file, { inline: true });
      if (result.error) {
        replaceMarker(box, marker, "");
        alertOf(box).textContent = result.error;
        say("");
      } else if (replaceMarker(box, marker, result.markdown)) {
        say(`${file.name} attached.`);
      } else {
        say(`${file.name} attached; its placeholder was removed.`);
      }
    } finally {
      markers.delete(marker);
      if (!markers.size) uploadsEnded(box);
    }
  };

  // The description's save held for the uploads, with the modal closed
  // meanwhile: send it as its form would (K89.3 says on the board when a save
  // of a closed modal fails). A held comment is dropped, as closing drops an
  // unsent comment.
  const saveClosed = async (form) => {
    let saved = false;
    try {
      const response = await fetch(form.action, {
        method: "POST",
        body: new FormData(form),
        headers: { "HX-Request": "true" },
        signal: AbortSignal.timeout(SAVE_TIMEOUT_MS),
      });
      saved = response.ok;
    } catch (error) {
      console.error(error);
    }
    const status = document.getElementById("board-status");
    if (!saved && status) {
      status.textContent = `${form.dataset.uploadKey}: ${form.dataset.inlineEdit} not saved.`;
    }
  };

  const uploadsEnded = (box) => {
    inFlight.delete(box);
    setUploading(box, false);
    const form = box.form;
    if (!form?.dataset.uploadQueued) return;
    delete form.dataset.uploadQueued;
    // Esc or Cancel meanwhile closed the description: nothing to save.
    if (form.hidden) return;
    if (form.isConnected) form.requestSubmit();
    else if (form.matches("[data-inline-edit]")) saveClosed(form);
  };

  const insertImages = (box, images) => {
    if (!images.length) return;
    const alert = alertOf(box);
    alert.textContent = "";
    if (!attachForm()) {
      alert.textContent = NOT_CONFIGURED;
      return;
    }
    for (const image of images) uploadInto(box, image);
  };

  // Capture, on the document: before htmx's own submit listener on the form.
  document.addEventListener(
    "submit",
    (event) => {
      const form = event.target;
      const box = form.querySelector?.(INLINE);
      if (!box || !inFlight.has(box)) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      form.dataset.uploadQueued = "true";
      // For saveClosed: the modal's key is gone once it is closed.
      form.dataset.uploadKey = document.getElementById("task-modal-key")?.textContent ?? "";
    },
    true,
  );

  document.addEventListener("click", async (event) => {
    const button = event.target.closest?.("[data-copy-link]");
    if (!button) return;
    const url = new URL(button.dataset.copyLink, window.location.origin).href;
    const status = document.getElementById("task-modal-status");
    try {
      await navigator.clipboard.writeText(url);
      if (status) status.textContent = "Link copied.";
    } catch (error) {
      console.error(error);
      if (status) status.textContent = `Copy failed. The link is ${url}`;
    }
    button.closest("details[data-menu]")?.removeAttribute("open");
  });
})();
