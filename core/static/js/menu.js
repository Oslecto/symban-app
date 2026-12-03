// Header avatar menu: a <details data-menu> disclosure. The browser already
// toggles it with click, Enter and Space and exposes its expanded state; this
// adds the two things <details> lacks: Esc closes it and returns focus to the
// avatar, and a click elsewhere closes it.
//
// K408.2: a menu whose own summary is hidden (the board's @ below 640px)
// opens from a [data-open-menu="<selector>"] button in another menu, and
// gives focus back to its data-return-focus element on Esc.
(function () {
  "use strict";
  function focusBack(menu) {
    const summary = menu.querySelector("summary");
    const away = menu.dataset.returnFocus && !summary.getClientRects().length;
    (away ? document.querySelector(menu.dataset.returnFocus) : summary)?.focus();
  }

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    document.querySelectorAll("details[data-menu][open]").forEach((menu) => {
      menu.open = false;
      focusBack(menu);
    });
  });

  document.addEventListener("click", (event) => {
    const opener = event.target.closest?.("[data-open-menu]");
    const target = opener && document.querySelector(opener.dataset.openMenu);
    document.querySelectorAll("details[data-menu][open]").forEach((menu) => {
      if (!menu.contains(event.target)) menu.open = false;
    });
    if (!target) return;
    opener.closest("details[data-menu]")?.removeAttribute("open");
    target.open = true;
    target.querySelector("a[href], button")?.focus();
  });
})();
