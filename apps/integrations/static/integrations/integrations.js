// Integrations pages (K134.5, integrations/*.html). Everything has a fallback
// without JS: the links that open the modals load the page with the modal
// open (?new, ?confirm=rotate) and the Mapping tab has a Preview button.
//
// - A link with data-opens="<dialog id>" opens that <dialog> as a modal
//   (showModal: the page behind is inert, Tab stays inside, Esc closes).
// - A modal the server rendered open is reopened as a modal.
// - When a modal closes, the focus goes to its data-return-to element and
//   the URL loses ?new / ?confirm, so a reload does not reopen it.
// - A click on the backdrop closes the modal.
// - Picking a kind or a tool in "New integration" names it after them
//   (a tool's preset, "Requests" for a public form, "Email" for an email
//   address), until the name is typed.
// - Rename in an integration's header (K153) swaps the title for its field
//   in place (?rename without JS); Cancel or Esc puts the title back, with
//   the stored name, and the focus on Rename.
// A block: classic scripts share one global scope.
(function () {
  "use strict";
  document.documentElement.dataset.js = "";

  const show = (dialog) => {
    if (dialog.open) dialog.close();
    dialog.showModal();
  };

  const replaceQuery = (edit) => {
    const url = new URL(location.href);
    edit(url.searchParams);
    history.replaceState(null, "", url);
  };

  // The dialog's own padding is part of the dialog too: tell the backdrop
  // apart by position.
  const onBackdrop = (dialog, click) => {
    const box = dialog.getBoundingClientRect();
    const inside =
      click.clientX >= box.left && click.clientX <= box.right &&
      click.clientY >= box.top && click.clientY <= box.bottom;
    return click.target === dialog && !inside;
  };

  for (const dialog of document.querySelectorAll("dialog[data-return-to]")) {
    dialog.addEventListener("close", () => {
      document.getElementById(dialog.dataset.returnTo)?.focus();
      replaceQuery((query) => {
        query.delete("new");
        query.delete("confirm");
      });
    });
    dialog.addEventListener("click", (click) => {
      if (onBackdrop(dialog, click)) dialog.close();
    });
    if (dialog.open) show(dialog);
  }

  document.addEventListener("click", (click) => {
    const link = click.target.closest("a[data-opens]");
    if (!link || click.button !== 0 || click.metaKey || click.ctrlKey || click.shiftKey) return;
    const dialog = document.getElementById(link.dataset.opens);
    if (!dialog) return;
    click.preventDefault();
    show(dialog);
  });

  const name = document.getElementById("new-integration-name");
  if (name) {
    const named = "input[name=preset], input[name=kind][data-default-name]";
    const defaultNames = new Set(
      [...document.querySelectorAll(named)].map((input) => input.dataset.defaultName),
    );
    // A tool is named after its preset; the other kinds by their own name.
    const defaultName = (input) =>
      input.name === "kind" && input.value === "tool"
        ? document.querySelector("input[name=preset]:checked")?.dataset.defaultName
        : input.dataset.defaultName;
    document.addEventListener("change", (change) => {
      const picked = change.target.closest("input[name=preset], input[name=kind]");
      const next = picked && defaultName(picked);
      if (next && (name.value === "" || defaultNames.has(name.value))) {
        name.value = next;
      }
    });
  }

  const rename = document.getElementById("integration-rename");
  if (rename) {
    const title = document.getElementById("integration-title");
    const opener = document.getElementById("integration-rename-open");
    const field = rename.elements.name;
    const count = document.getElementById("integration-rename-count");
    const counted = () => {
      count.textContent = `${field.value.length}/${field.maxLength} · `;
    };
    const open = () => {
      title.hidden = true;
      rename.hidden = false;
      counted();
      field.focus();
      field.select();
    };
    const close = () => {
      // An error from the last try belongs to that try.
      document.getElementById("integration-rename-error")?.remove();
      field.setAttribute("aria-invalid", "false");
      field.setAttribute("aria-describedby", "integration-rename-hint");
      field.value = field.dataset.name;
      rename.hidden = true;
      title.hidden = false;
      replaceQuery((query) => query.delete("rename"));
      opener.focus();
    };
    const plainClick = (click) =>
      click.button === 0 && !click.metaKey && !click.ctrlKey && !click.shiftKey;
    opener.addEventListener("click", (click) => {
      if (!plainClick(click)) return;
      click.preventDefault();
      open();
    });
    document.getElementById("integration-rename-cancel").addEventListener("click", (click) => {
      if (!plainClick(click)) return;
      click.preventDefault();
      close();
    });
    rename.addEventListener("keydown", (key) => {
      if (key.key !== "Escape") return;
      key.preventDefault();
      close();
    });
    field.addEventListener("input", counted);
    if (!rename.hidden) counted();
  }
})();
