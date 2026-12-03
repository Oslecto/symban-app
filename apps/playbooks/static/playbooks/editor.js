// The playbook/role edit page (K44.2): keep the character counter current.
// Cmd/Ctrl+Enter saves through js/send_keys.js (K362, data-send-shortcut).
// The page works without it (plain POST).
// A block, not the global scope: classic scripts share one (see tasks/modal.js).
(function () {
  "use strict";
    const form = document.querySelector("[data-doc-editor]");
    const area = form && form.querySelector("textarea");
    const count = form && form.querySelector("[data-doc-count]");
    if (form && area && count) {
        const format = new Intl.NumberFormat("en-US");
        // Code points, as the server counts them (Python len), not UTF-16 units.
        area.addEventListener("input", () => {
            count.textContent = format.format(Array.from(area.value).length);
        });
    }
})();
