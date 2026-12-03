// The board's search box (K443, boards/_board_search.html). The server
// filters (?q=); this sends the view in force with the new text, since the
// label and field filters change without redrawing the box, focuses the
// box on "/" and clears it on Esc.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.BoardSearch = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // `path` with the board's view (`viewQuery`, "?labels=1&f.x=set") and
  // the search `q`, in the server's order: subtasks, labels, q, fields.
  function searchUrl(path, viewQuery, q) {
    const kept = [...new URLSearchParams(viewQuery || "")].filter(([name]) => name !== "q");
    const at = kept.findIndex(([name]) => name.startsWith("f."));
    const text = (q || "").trim();
    if (text) kept.splice(at === -1 ? kept.length : at, 0, ["q", text]);
    const query = new URLSearchParams(kept).toString().replaceAll("%2C", ",");
    return query ? `${path}?${query}` : path;
  }

  // Whether "/" should go to the box: not while typing elsewhere.
  function typing(target) {
    if (!target || !target.closest) return false;
    return Boolean(target.closest("input, textarea, select, [contenteditable]:not([contenteditable='false'])"));
  }

  if (typeof document === "undefined") return { searchUrl, typing };

  const form = () => document.getElementById("board-search");

  document.addEventListener("htmx:configRequest", (event) => {
    const box = form();
    if (!box || event.detail.elt !== box) return;
    for (const name of Object.keys(event.detail.parameters)) delete event.detail.parameters[name];
    const view = document.getElementById("board-content")?.dataset.viewQuery;
    event.detail.path = searchUrl(box.getAttribute("action"), view, box.elements.q.value);
  });

  document.addEventListener("keydown", (event) => {
    const box = form();
    if (!box) return;
    const input = box.elements.q;
    if (event.key === "/" && !event.ctrlKey && !event.metaKey && !event.altKey && !typing(event.target)) {
      if (document.querySelector("dialog[open]")) return;
      event.preventDefault();
      input.focus();
      input.select();
    } else if (event.key === "Escape" && event.target === input && input.value) {
      event.preventDefault();
      input.value = "";
      htmx.trigger(box, "submit");
    }
  });
});
