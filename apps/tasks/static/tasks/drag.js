// Drag and drop of cards between and within columns (SortableJS, #16).
// Optimistic: Sortable has already moved the card when onEnd fires; the move
// is then POSTed to the same move_task use case the MCP tool uses. If the
// server refuses (or is unreachable) the card goes back where it was and
// #board-move-error (role="alert") shows why, with the server's message when
// it sent one. A success is announced in #board-status and clears the error.
// A blocked card dragged right (409, K212.2) slides back and the reason shows
// in a toast instead (js/toast.js).
// The keyboard alternative is "Move to" in the task modal.
(function () {
  "use strict";
  const csrfToken = document.querySelector("meta[name=csrf-token]")?.content;
  const status = document.getElementById("board-status");
  const moveError = document.getElementById("board-move-error");

  function showMoveError(message) {
    moveError.textContent = message;
    moveError.hidden = false;
  }

  // move_task_view refuses with the domain message as text/plain; anything
  // else (a 404 or 500 page, a proxy error) gets the generic sentence.
  async function refusalReason(response) {
    if (!response.headers.get("content-type")?.startsWith("text/plain")) return null;
    return (await response.text()).trim() || null;
  }

  function updateCount(list) {
    const count = document.getElementById(`count-${list.dataset.columnId}`);
    if (!count) return;
    // A done subtask keeps a hidden place in its column (K54): not counted.
    const n = list.querySelectorAll(":scope > li:not([hidden])").length;
    count.textContent = n;
    if (count.dataset.of) {
      count.setAttribute("aria-label", `${n} of ${count.dataset.of} cards`);
      return;
    }
    count.setAttribute("aria-label", `${n} task${n === 1 ? "" : "s"}`);
  }

  function columnName(list) {
    const heading = document.getElementById(`column-${list.dataset.columnId}`);
    return heading?.querySelector("[data-column-name]")?.textContent.trim();
  }

  const RETURN_MS = 250;

  // Slides from where it was dropped to its old place (FLIP); instant when the
  // person asks for reduced motion.
  function putBack(event) {
    const dropped = event.item.getBoundingClientRect();
    const others = [...event.from.children].filter((child) => child !== event.item);
    event.from.insertBefore(event.item, others[event.oldIndex] ?? null);
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const back = event.item.getBoundingClientRect();
    const offset = `translate(${dropped.left - back.left}px, ${dropped.top - back.top}px)`;
    event.item.animate([{ transform: offset }, { transform: "none" }], {
      duration: RETURN_MS,
      easing: "cubic-bezier(.2,.8,.2,1)",
    });
  }

  async function onEnd(event) {
    if (event.from === event.to && event.oldIndex === event.newIndex) return;
    const card = event.item.querySelector("[data-task]");
    const title = card.querySelector("h3").textContent.trim();
    [event.from, event.to].forEach(updateCount);
    const body = new FormData();
    body.append("column_id", event.to.dataset.columnId);
    body.append("position", event.newIndex);
    // The board's live updates (tasks/live.js) hold back while the move is
    // under way, so an older answer never puts the card back.
    document.dispatchEvent(new Event("board:change-started"));
    try {
      const response = await fetch(card.dataset.moveUrl, {
        method: "POST",
        body,
        headers: { "X-CSRFToken": csrfToken, "HX-Request": "true" },
      });
      if (response.status === 409) {
        putBack(event);
        [event.from, event.to].forEach(updateCount);
        window.showToast(await response.text());
        return;
      }
      if (!response.ok) {
        refuse(event, title, await refusalReason(response));
        return;
      }
      moveError.hidden = true;
      status.textContent = `Moved “${title}” to ${columnName(event.to)}.`;
    } catch (error) {
      console.error(error);
      refuse(event, title, null);
    } finally {
      document.dispatchEvent(new Event("board:change-ended"));
    }
  }

  function refuse(event, title, reason) {
    putBack(event);
    [event.from, event.to].forEach(updateCount);
    const back = `“${title}” is back in ${columnName(event.from)}.`;
    showMoveError(reason ? `Could not move the card: ${reason} ${back}` : `Could not move the card. ${back}`);
  }

  function makeSortable(list) {
    if (list.dataset.sortable) return;
    list.dataset.sortable = "true";
    Sortable.create(list, {
      group: "cards",
      animation: 150,
      ghostClass: "opacity-40",
      // A live move's collapsing gap (tasks/motion.js) is not a card.
      filter: "[data-motion-spacer]",
      // On touch, a short hold starts a drag so a swipe still scrolls the board.
      delay: 150,
      delayOnTouchOnly: true,
      // A dragged card loses its "changed by others" outline (tasks/live.js, K40).
      onStart: (event) => {
        const taskId = event.item.querySelector("[data-task]")?.dataset.task;
        document.dispatchEvent(new CustomEvent("board:drag-started", { detail: { taskId } }));
      },
      onEnd,
    });
  }

  // On the first load and on content htmx swaps in later (the columns the task
  // modal re-fetches after a change, tasks/modal.js).
  htmx.onLoad((root) => root.querySelectorAll("ol[data-cards]").forEach(makeSortable));
})();
