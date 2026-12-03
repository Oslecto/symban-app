// "Connect an AI app" assistant (K121.3, agents/_connect_wizard.html).
//
// The server renders every step at once (the page without JS shows them all,
// a static guide); this script shows one step at a time:
// - Opening (any command="show-modal" commandfor="connect-wizard" button)
//   starts again at step 1 with the server's default choice, focused.
// - Step 1 picks the app; step 2 shows only that app's steps (and, for an app
//   used in several places, such as Grok, only the place picked), or the
//   access key form for "A script or tool"; step 3 is "Sign in and Approve".
// - Tab and Shift+Tab cycle inside the dialog (the explicit focus trap; a
//   native modal still lets Tab reach the browser's own controls).
// - Esc and × close it (native) and focus goes back to the button that
//   opened it. Closed after reaching step 3, the page reloads instead, so
//   Connect AI lists the app just approved (no live check: K123).
// Wrapped in a block: classic scripts share one global scope.
(function () {
  "use strict";
  const dialog = document.getElementById("connect-wizard");
  if (dialog) {
    const title = document.getElementById("cw-title");
    const progress = dialog.querySelector(".cw-progress");
    const steps = [...dialog.querySelectorAll("[data-cw-step]")];
    const appPanels = [...dialog.querySelectorAll("[data-cw-app]")];
    const keyForm = dialog.querySelector("[data-cw-script]");
    const doneUrl = dialog.querySelector('[data-cw-step="3"] a[href]')?.href;
    let current = 1;
    let opener = null;
    let reachedApprove = false;

    const visible = (element) => element.getClientRects().length > 0;
    const focusables = () =>
      [
        ...dialog.querySelectorAll(
          "a[href], button:not([disabled]), input:not([disabled]), select, textarea",
        ),
      ].filter((element) => visible(element) && !(element.type === "radio" && !element.checked));

    const chosenApp = () => dialog.querySelector('input[name="cw-app"]:checked')?.value;

    // The place of `panel` to show: the one picked, or its only one.
    const chosenPlace = (panel) => {
      const picked = panel.querySelector('input[type="radio"]:checked');
      return picked
        ? panel.querySelector(`[data-cw-place="${picked.value}"]`)
        : panel.querySelector("[data-cw-place]");
    };

    const showApp = () => {
      const app = chosenApp();
      let place = null;
      for (const panel of appPanels) {
        panel.hidden = panel.dataset.cwApp !== app;
        if (panel.hidden) continue;
        place = chosenPlace(panel);
        for (const candidate of panel.querySelectorAll("[data-cw-place]")) {
          candidate.hidden = candidate !== place;
        }
        dialog.querySelector("[data-cw-target]").textContent = panel.dataset.target;
      }
      if (place) {
        const who = dialog.querySelector("[data-cw-who]");
        const name = place.dataset.name;
        who.textContent = name.charAt(0).toUpperCase() + name.slice(1);
      }
    };

    const firstFocus = (step) => {
      if (step === 1) return dialog.querySelector('input[name="cw-app"]:checked');
      if (step === 3) return steps[2].querySelector("a[href]");
      if (chosenApp() === "script") return document.getElementById("cw-key-label");
      const app = appPanels.find((panel) => !panel.hidden);
      return app?.querySelector('input[type="radio"]:checked') ?? dialog.querySelector("[data-copy]");
    };

    const show = (step) => {
      current = step;
      const script = chosenApp() === "script";
      for (const section of steps) section.hidden = Number(section.dataset.cwStep) !== step;
      if (step === 2) {
        showApp();
        // The app panels are showApp's; the rest is the app path or the key.
        for (const part of steps[1].children) {
          if (part === keyForm) part.hidden = !script;
          else if (!part.dataset.cwApp) part.hidden = script;
        }
      }
      if (step === 3) reachedApprove = true;
      title.textContent = script && step > 1 ? title.dataset.scriptTitle : title.dataset.title;
      progress.setAttribute("aria-label", `Step ${step} of 3`);
      [...progress.children].forEach((bar, index) => bar.classList.toggle("on", index < step));
      const target = firstFocus(step);
      if (dialog.open) {
        target?.focus();
        return;
      }
      // Opening: showModal() focuses the [autofocus] element itself, at once.
      for (const element of dialog.querySelectorAll("[autofocus]")) {
        element.removeAttribute("autofocus");
      }
      target?.setAttribute("autofocus", "");
    };

    const reset = () => {
      for (const input of dialog.querySelectorAll("input")) {
        if (input.type === "radio") input.checked = input.defaultChecked;
        else if (!input.readOnly && input.type !== "hidden") input.value = "";
      }
      reachedApprove = false;
      show(1);
    };

    // beforetoggle runs before the dialog opens: activeElement is still the
    // button that opened it, and reset() can name the [autofocus] element.
    dialog.addEventListener("beforetoggle", (event) => {
      if (event.newState !== "open") return;
      opener = document.activeElement;
      reset();
    });
    dialog.addEventListener("close", () => {
      if (reachedApprove && doneUrl) {
        window.location.assign(doneUrl);
        return;
      }
      if (opener?.isConnected) opener.focus();
    });

    dialog.addEventListener("click", (event) => {
      const control = event.target.closest("[data-cw-next], [data-cw-back], [data-cw-to-script]");
      if (!control) return;
      if (control.matches("[data-cw-to-script]")) {
        event.preventDefault();
        document.getElementById("cw-app-script").checked = true;
        show(2);
      } else if (control.matches("[data-cw-next]")) {
        show(current + 1);
      } else {
        show(current - 1);
      }
    });

    // Picking a place (grok.com / Grok Bot) swaps the steps below it; the
    // radio keeps the focus, because nothing around it is re-rendered.
    dialog.addEventListener("change", (event) => {
      if (event.target.closest("[data-cw-app]")) showApp();
    });

    dialog.addEventListener("keydown", (event) => {
      if (event.key !== "Tab") return;
      const items = focusables();
      if (items.length === 0) return;
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement;
      if (event.shiftKey && (active === first || active === dialog)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && active === last) {
        event.preventDefault();
        first.focus();
      }
    });

    dialog.dataset.ready = "";
    show(1);
  }
})();
