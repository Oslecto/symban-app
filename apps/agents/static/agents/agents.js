// An agent's page (K409.2, agents/agent.html; it took over from the Agents
// page's modals, K121.4). Everything here has a fallback without JS.
//
// - The confirmations (Archive, Revoke old key) open with
//   command="show-modal" (no JS); this opens them in browsers without
//   invoker commands.
// - The Image field previews its choice (K219.2).
// A block: classic scripts share one global scope.
(function () {
  "use strict";
  if (!("command" in HTMLButtonElement.prototype)) {
    document.addEventListener("click", (click) => {
      const button = click.target.closest('button[command="show-modal"]');
      document.getElementById(button?.getAttribute("commandfor"))?.showModal();
    });
  }

  // K219.2: the Image field previews the chosen file (object-fit shows
  // the centered square the server keeps), or the initial while "Remove
  // image" is ticked. Only Save changes anything; without JS, Save alone.
  for (const field of document.querySelectorAll("[data-image-field]")) {
    const preview = field.querySelector("[data-image-preview]");
    const upload = field.querySelector('input[type="file"]');
    const remove = field.querySelector('input[name="remove_image"]');
    const saved = preview.innerHTML;
    let chosen = null;
    upload.addEventListener("change", () => {
      if (chosen) URL.revokeObjectURL(chosen);
      chosen = null;
      if (!upload.files.length) {
        preview.innerHTML = saved;
        return;
      }
      if (remove) remove.checked = false;
      chosen = URL.createObjectURL(upload.files[0]);
      const image = document.createElement("img");
      image.src = chosen;
      image.alt = "";
      preview.replaceChildren(image);
    });
    remove?.addEventListener("change", () => {
      if (remove.checked) {
        upload.value = "";
        preview.textContent = preview.dataset.initial;
      } else {
        preview.innerHTML = saved;
      }
    });
  }
})();
