// "+ New board" dialog (#12). The switcher's link loads
// boards/_new_board_dialog.html into #new-board-slot with htmx; this opens it
// as a modal (the board behind is inert), closes it on ×, Cancel, Esc (the
// dialog's own `cancel`) and a click on the backdrop, and gives focus back to
// the switcher's board name. An invalid name comes back as the form alone
// (422), swapped in place, and focus goes to the field to fix; on success the
// server redirects the page (HX-Redirect).
// A block: classic scripts share one global scope (tasks/modal.js has its own
// `slot`).
(function () {
  "use strict";
  const slot = document.getElementById("new-board-slot");

  if (slot) {
    const switcher = document.querySelector("details[data-switcher]");

    // A click on the dialog's own padding also targets the dialog, so the
    // backdrop is told apart by position.
    function onBackdrop(dialog, click) {
      const box = dialog.getBoundingClientRect();
      const inside =
        click.clientX >= box.left && click.clientX <= box.right &&
        click.clientY >= box.top && click.clientY <= box.bottom;
      return click.target === dialog && !inside;
    }

    function open(dialog) {
      if (switcher) switcher.open = false;
      dialog.addEventListener("click", (click) => {
        if (onBackdrop(dialog, click) || click.target.closest("[data-close-dialog]")) dialog.close();
      });
      dialog.addEventListener("close", () => {
        slot.replaceChildren();
        switcher?.querySelector("summary")?.focus();
      });
      dialog.showModal();
      dialog.querySelector("#new-board-name")?.focus();
    }

    // htmx:load fires on content htmx just added (the swapped-out form is
    // detached, so its own events never reach the page).
    document.body.addEventListener("htmx:load", (event) => {
      const added = event.target;
      if (added.id === "new-board-dialog") open(added);
      else if (added.id === "new-board-form") added.querySelector('[aria-invalid="true"]')?.focus();
    });
  }

  // K68: the card key prefix follows the name (its first letter A-Z, accents
  // dropped, as apps/boards/domain/key_prefix.py) until the person types their
  // own; emptying it hands it back to the name. Blank also means that default on
  // the server, so without JS nothing is lost.
  function defaultKeyPrefix(name) {
    const letter = name.normalize("NFKD").toUpperCase().match(/[A-Z]/);
    return letter ? letter[0] : "T";
  }

  document.addEventListener("input", (event) => {
    const form = event.target.closest("#new-board-form");
    const prefix = form?.querySelector("[data-key-prefix]");
    if (!prefix || event.target.name !== "name") return;
    // Follow the name while the field is empty or still holds what we wrote.
    if (prefix.value && prefix.value !== prefix.dataset.auto) return;
    const name = event.target.value.trim();
    prefix.value = prefix.dataset.auto = name ? defaultKeyPrefix(name) : "";
  });
})();
