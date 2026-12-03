// Copy and Reveal for the one-time connection panel (agents page).
//
// Copy: copies the input named by data-copy, using its data-copy-value when
// it has one (the header field shows a masked token, but Copy must put the
// real "Bearer <token>" on the clipboard). Selecting the field by hand still
// works where the Clipboard API is unavailable (non-HTTPS), so on failure the
// secret is revealed and selected.
//
// The result is also written into the sr-only role="status" region next to
// the button (id "<input id>-copy-status") so screen readers announce it.
//
// Reveal: toggles the input named by data-reveal between its data-masked and
// data-revealed values; aria-pressed carries the state. The button reads
// "Hide" while revealed and its own first label otherwise ("Reveal" on the
// agents page, "Show" on Connect AI since K121.2).
//
// One function scope: the board page (K196) also loads boards/columns.js,
// whose global `announce` would otherwise replace this one.
(function () {
  "use strict";

  function setRevealed(input, revealed) {
    input.value = revealed ? input.dataset.revealed : input.dataset.masked;
    const toggle = document.querySelector(`button[data-reveal="${input.id}"]`);
    if (!toggle) return;
    toggle.setAttribute("aria-pressed", String(revealed));
    toggle.dataset.label ??= toggle.textContent;
    toggle.textContent = revealed ? "Hide" : toggle.dataset.label;
  }

  function announce(input, message) {
    const status = document.getElementById(`${input.id}-copy-status`);
    // Clear first so a repeated identical result is announced again.
    status.textContent = "";
    setTimeout(() => {
      status.textContent = message;
    }, 100);
  }

  async function copy(button) {
    const input = document.getElementById(button.dataset.copy);
    try {
      await navigator.clipboard.writeText(input.dataset.copyValue ?? input.value);
      button.textContent = "Copied";
      announce(input, "Copied to clipboard.");
    } catch (error) {
      // Clipboard refused (permissions, non-secure origin): show the real
      // value selected for Ctrl/Cmd+C, and the button says so.
      console.warn("Clipboard unavailable", error);
      if (input.dataset.revealed) setRevealed(input, true);
      // Keep it running (K202) keeps its message in a closed <details>:
      // open it so the selected text is there to copy.
      const disclosure = input.closest("details");
      if (disclosure) disclosure.open = true;
      input.select();
      button.textContent = "Press Ctrl+C to copy";
      announce(input, "Copy failed. The value is selected; press Ctrl+C to copy.");
    }
  }

  document.addEventListener("click", (event) => {
    const copyButton = event.target.closest("button[data-copy]");
    if (copyButton) {
      copy(copyButton);
      return;
    }
    const revealButton = event.target.closest("button[data-reveal]");
    if (revealButton) {
      const input = document.getElementById(revealButton.dataset.reveal);
      setRevealed(input, revealButton.getAttribute("aria-pressed") !== "true");
    }
  });
})();
