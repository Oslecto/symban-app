// The "Boards" area (K403.2): its Archive confirmations open with
// command="show-modal" (no JS); this opens them in browsers without invoker
// commands, as agents.js does. A block, not the global scope: classic
// scripts share one (see tasks/modal.js).
(function () {
  "use strict";
  if (!("command" in HTMLButtonElement.prototype)) {
    document.addEventListener("click", (click) => {
      const button = click.target.closest('button[command="show-modal"]');
      document.getElementById(button?.getAttribute("commandfor"))?.showModal();
    });
  }
})();
