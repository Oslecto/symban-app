// Column editing on the board (#13). The column menu's forms and "+ Column"
// post with htmx and swap #board-content out of the redirected board page
// (their hx-* attributes), so the flash and the columns re-render without a
// full reload. This script adds what the swap loses:
// - focus: the swapped-out control is gone, so focus goes to the element its
//   form names in data-focus-after (e.g. the same column's menu button);
// - the flash is read out in #board-status (outside the swapped part);
// - dragging a column by its grip ([data-column-handle], SortableJS) posts
//   the whole new order, as "Move left/right" do; the keyboard way is those
//   buttons.
// A block: classic scripts share one global scope.
(function () {
  "use strict";
  const csrfToken = document.querySelector("meta[name=csrf-token]")?.content;
  const boardStatus = document.getElementById("board-status");
  let focusAfter = null;

  document.body.addEventListener("htmx:beforeRequest", (event) => {
    const form = event.detail.elt.closest?.("form[data-column-action]");
    if (form) focusAfter = form.dataset.focusAfter;
  });

  function announce(content) {
    const flash = content.querySelector("[data-board-messages]");
    if (!flash || !boardStatus) return;
    // Emptied first so the same sentence twice is read out twice.
    boardStatus.textContent = "";
    setTimeout(() => (boardStatus.textContent = flash.textContent.trim().replace(/\s+/g, " ")), 50);
  }

  function reorder(columns, focusId) {
    const ids = [...columns.querySelectorAll(":scope > section[data-column]")].map((s) => s.dataset.column);
    focusAfter = `#column-menu-${focusId}`;
    htmx.ajax("POST", columns.dataset.reorderUrl, {
      values: { column_ids: ids.join(",") },
      headers: { "X-CSRFToken": csrfToken },
      target: "#board-content",
      select: "#board-content",
      swap: "outerHTML",
    });
  }

  function makeColumnsSortable(columns) {
    if (columns.dataset.columnsSortable) return;
    columns.dataset.columnsSortable = "true";
    Sortable.create(columns, {
      handle: "[data-column-handle]",
      draggable: "section[data-column]",
      animation: 150,
      ghostClass: "opacity-40",
      onEnd: (event) => {
        if (event.oldIndex !== event.newIndex) reorder(columns, event.item.dataset.column);
      },
    });
  }

  htmx.onLoad((root) => {
    // Only after a column control's own request: the task modal re-fetches
    // #board-content too and puts focus back on its card itself.
    const content = root.id === "board-content" && focusAfter !== null ? root : null;
    if (content) {
      announce(content);
      const target = focusAfter && document.querySelector(focusAfter);
      (target || document.getElementById("add-column"))?.focus();
      focusAfter = null;
    }
    const columns = root.querySelector?.("#board-columns") || (root.id === "board-columns" ? root : null);
    if (columns && window.Sortable) makeColumnsSortable(columns);
  });
})();
