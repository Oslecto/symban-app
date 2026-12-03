// The public form's page (K135.2): once sent, the button is disabled and
// says "Sending…", so a second click does nothing. The server dedupes a
// double send anyway (one task per page); this only says it is on its way.
// Coming back to the page from the history re-enables it.
(function () {
  "use strict";
    const form = document.querySelector("[data-public-form]");
    if (form) {
        const button = form.querySelector("button[type=submit]");
        const label = button.textContent;
        form.addEventListener("submit", () => {
            button.disabled = true;
            button.setAttribute("aria-busy", "true");
            button.textContent = button.dataset.sendingLabel;
        });
        window.addEventListener("pageshow", () => {
            button.disabled = false;
            button.removeAttribute("aria-busy");
            button.textContent = label;
        });
    }
})();
