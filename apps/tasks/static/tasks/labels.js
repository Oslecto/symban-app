// Labels popover on the open card (K158.2). The server renders the list,
// the form and the delete confirm; this keeps focus, the keyboard and the
// bottom sheet, and asks the board to redraw after a rename or a delete.
(function () {
  "use strict";
  const SHEET = window.matchMedia("(max-width: 640px)");
  const HOSTS = ["labels-popover", "labels-scrim", "label-confirm"];
  let triggerId = "labels-rail";

  function byId(id) {
    return document.getElementById(id);
  }

  function popover() {
    const pop = byId("labels-popover");
    return pop && !pop.hidden ? pop : null;
  }

  function confirmOpen() {
    const box = byId("label-confirm");
    return box && !box.hidden ? box : null;
  }

  function layer() {
    return confirmOpen() || popover();
  }

  function shown(element) {
    if (element.checkVisibility) return element.checkVisibility();
    return !element.closest("[hidden]") && element.getClientRects().length > 0;
  }

  function focusables(root) {
    const selector =
      'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
    return [...root.querySelectorAll(selector)].filter(shown);
  }

  // The card is a modal dialog (top layer). A popover moved to document.body
  // paints behind that layer, so these hosts stay inside the dialog. The
  // dialog scrolls, so coordinates include its scroll offset.
  function place() {
    const pop = popover();
    const dialog = byId("task-modal");
    if (!pop || !dialog) return;
    const sheet = SHEET.matches || window.innerWidth <= 640;
    pop.classList.toggle("label-sheet", sheet);
    const scrim = byId("labels-scrim");
    if (scrim) scrim.hidden = !sheet;
    if (sheet) {
      const height = Math.min(pop.offsetHeight, dialog.clientHeight * 0.85);
      const top = dialog.scrollTop + dialog.clientHeight - height;
      pop.style.setProperty("left", "0", "important");
      pop.style.setProperty("right", "0", "important");
      pop.style.setProperty("width", "100%", "important");
      pop.style.setProperty("max-height", "85%", "important");
      pop.style.setProperty("top", `${Math.max(dialog.scrollTop + 8, top)}px`, "important");
      pop.style.setProperty("bottom", "auto", "important");
      return;
    }
    for (const prop of ["left", "right", "width", "max-height", "top", "bottom"]) {
      pop.style.removeProperty(prop);
    }
    const trigger = byId(triggerId) || byId("labels-rail");
    if (!trigger) return;
    const dialogRect = dialog.getBoundingClientRect();
    const triggerRect = trigger.getBoundingClientRect();
    const width = pop.offsetWidth || 304;
    let left = triggerRect.left - dialogRect.left + dialog.scrollLeft;
    left = Math.max(8, Math.min(left, dialog.clientWidth - width - 8));
    let top = triggerRect.bottom - dialogRect.top + dialog.scrollTop + 6;
    pop.style.left = `${left}px`;
    pop.style.top = `${top}px`;
    if (top + pop.offsetHeight > dialog.scrollTop + dialog.clientHeight - 8) {
      top = Math.max(dialog.scrollTop + 8, triggerRect.top - dialogRect.top + dialog.scrollTop - pop.offsetHeight - 6);
      pop.style.top = `${top}px`;
    }
  }

  function expanded(open) {
    document.querySelectorAll("[data-labels-open]").forEach((button) => {
      button.setAttribute("aria-expanded", open && button.id === triggerId ? "true" : "false");
    });
  }

  function closePopover(restore) {
    const pop = byId("labels-popover");
    if (!pop || pop.hidden) return;
    pop.hidden = true;
    const scrim = byId("labels-scrim");
    if (scrim) scrim.hidden = true;
    expanded(false);
    if (restore) (byId(triggerId) || byId("labels-rail"))?.focus();
  }

  function closeConfirm(restore) {
    const box = byId("label-confirm");
    if (!box || box.hidden) return;
    box.hidden = true;
    box.replaceChildren();
    if (restore) byId("label-delete")?.focus();
  }

  function openPopover() {
    const pop = byId("labels-popover");
    if (!pop) return;
    pop.hidden = false;
    expanded(true);
    place();
    const focusId = pop.querySelector("[data-return-focus]")?.dataset.returnFocus;
    const target = (focusId && byId(focusId)) || pop.querySelector("[autofocus]") || pop.querySelector("#label-search, #label-name");
    target?.focus();
  }

  function visibleChecks(root) {
    return [...root.querySelectorAll(".label-check input[type=checkbox]")].filter(
      (input) => !input.closest("li")?.hidden,
    );
  }

  function filterList(root) {
    const search = root.querySelector("#label-search");
    if (!search) return;
    const query = search.value.trim().toLowerCase();
    const rows = [...root.querySelectorAll("[data-label-name]")];
    let shown = 0;
    for (const row of rows) {
      const match = !query || row.dataset.labelName.toLowerCase().includes(query);
      row.hidden = !match;
      if (match) shown += 1;
    }
    const exact = rows.some((row) => row.dataset.labelName.toLowerCase() === query);
    const button = root.querySelector("#label-create");
    if (button) {
      const typed = search.value.trim();
      button.textContent = query && !exact ? `Create label “${typed}”` : "Create a new label";
    }
    const empty = root.querySelector("#label-no-match");
    if (empty) {
      empty.hidden = !query || shown > 0 || rows.length === 0;
      empty.textContent = `No labels match “${search.value.trim()}”.`;
    }
  }

  function preview(root) {
    const name = root.querySelector("#label-name");
    const text = root.querySelector("[data-label-preview]");
    if (!name || !text) return;
    const typed = name.value.trim();
    text.textContent = typed || "Label name";
    text.parentElement.style.opacity = typed ? "1" : "0.75";
  }

  function onColor(radio) {
    const root = radio.closest(".label-pop");
    const swatch = radio.closest(".label-swatch");
    const pill = root?.querySelector("[data-label-preview-pill]");
    if (pill && swatch) pill.style.setProperty("--c", swatch.style.getPropertyValue("--c"));
    const selected = root?.querySelector("[data-selected-color]");
    if (selected) selected.textContent = radio.getAttribute("aria-label") || "";
  }

  function arrows(event) {
    const pop = popover();
    if (!pop || confirmOpen()) return;
    const search = pop.querySelector("#label-search");
    const checks = visibleChecks(pop);
    const create = pop.querySelector("#label-create");
    if (event.target === search) {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        (checks[0] || create)?.focus();
      } else if (event.key === "Enter") {
        event.preventDefault();
        if (checks.length === 1) checks[0].click();
        else if (checks.length === 0 && search.value.trim()) create?.click();
      }
      return;
    }
    if (!event.target.matches?.(".label-check input")) return;
    const index = checks.indexOf(event.target);
    if (event.key === "ArrowDown") {
      event.preventDefault();
      (checks[index + 1] || create)?.focus();
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      (checks[index - 1] || search)?.focus();
    } else if (event.key === "Enter") {
      event.preventDefault();
      event.target.click();
    }
  }

  function trap(event) {
    const root = layer();
    if (!root || event.key !== "Tab") return;
    const items = focusables(root);
    if (items.length === 0) return;
    const first = items[0];
    const last = items[items.length - 1];
    const active = document.activeElement;
    if (event.shiftKey && (active === first || !root.contains(active))) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && active === last) {
      event.preventDefault();
      first.focus();
    }
  }

  document.addEventListener("click", (event) => {
    const trigger = event.target.closest?.("[data-labels-open]");
    if (trigger?.id) triggerId = trigger.id;
  });

  // The edit form's Delete link sits in a form htmx already owns, and that
  // click was not issuing the GET. Ask for the confirm directly.
  document.addEventListener(
    "click",
    (event) => {
      const del = event.target.closest?.("#label-delete");
      if (del) {
        event.preventDefault();
        event.stopPropagation();
        htmx.ajax("GET", del.getAttribute("href"), { target: "#label-confirm", swap: "innerHTML" });
        return;
      }
      const confirmDelete = event.target.closest?.("#label-confirm-delete");
      if (!confirmDelete) return;
      event.preventDefault();
      event.stopPropagation();
      const form = confirmDelete.closest("form");
      const token = form?.querySelector("[name=csrfmiddlewaretoken]")?.value;
      htmx.ajax("POST", form?.getAttribute("action") || confirmDelete.getAttribute("hx-post"), {
        target: "#labels-popover",
        swap: "innerHTML",
        values: token ? { csrfmiddlewaretoken: token } : {},
      });
    },
    true,
  );

  document.addEventListener(
    "keydown",
    (event) => {
      if (!layer()) return;
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        if (confirmOpen()) closeConfirm(true);
        else closePopover(true);
        return;
      }
      if (event.key === "Tab") {
        trap(event);
        event.stopPropagation();
      }
      arrows(event);
    },
    true,
  );

  document.addEventListener(
    "cancel",
    (event) => {
      if (event.target?.id !== "task-modal" || !layer()) return;
      event.preventDefault();
      if (confirmOpen()) closeConfirm(true);
      else closePopover(true);
    },
    true,
  );

  document.addEventListener("mousedown", (event) => {
    if (!layer()) return;
    const target = event.target;
    if (target.closest?.("#labels-popover, #label-confirm, #labels-scrim, [data-labels-open]")) return;
    closeConfirm(false);
    closePopover(false);
  });

  document.addEventListener("click", (event) => {
    if (event.target.closest?.("[data-labels-close]")) {
      event.preventDefault();
      closePopover(true);
    }
    if (event.target.id === "labels-scrim") closePopover(true);
    if (event.target.closest?.("[data-label-cancel]")) {
      event.preventDefault();
      closeConfirm(true);
    }
    const radio = event.target.closest?.(".label-swatch input");
    if (radio) onColor(radio);
  });

  document.addEventListener("input", (event) => {
    if (event.target.id === "label-search") filterList(event.target.closest(".label-pop"));
    if (event.target.id === "label-name") preview(event.target.closest(".label-pop"));
  });

  window.addEventListener("resize", place);

  document.body.addEventListener("htmx:afterSwap", (event) => {
    const target = event.detail.target;
    if (!target) return;
    if (target.id === "labels-popover" || target.closest?.("#labels-popover")) openPopover();
    if (target.id === "label-confirm" || target.closest?.("#label-confirm")) {
      const box = byId("label-confirm");
      if (!box) return;
      box.hidden = false;
      box.querySelector("#label-confirm-cancel")?.focus();
    }
  });

  document.body.addEventListener("labels-changed", () => {
    document.dispatchEvent(new Event("board:refresh"));
  });

  document.body.addEventListener("htmx:beforeSwap", (event) => {
    if (event.detail.target?.id !== "task-modal-slot") return;
    for (const id of HOSTS) {
      const element = byId(id);
      if (element && !event.detail.target.contains(element)) element.remove();
    }
  });
})();
