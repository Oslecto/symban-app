// Board switcher: a <details data-menu data-switcher> disclosure, so click,
// Enter and Space open it without JS, and core/static/js/menu.js already
// closes it on Esc (focus back on the board name) and on click elsewhere.
// This adds the keyboard path of the v6 prototype: ArrowDown on the board name
// opens it, opening focuses the search (or the current board), arrows move
// between the search and the boards, Enter in the search opens the first
// match, and tabbing out closes it.
(function () {
  "use strict";
  const switcher = document.querySelector("details[data-switcher]");

  if (switcher) {
    const search = () => switcher.querySelector("input[type=search]");
    const links = () => [...switcher.querySelectorAll("[data-switcher-options] a")];

    switcher.addEventListener("toggle", () => {
      if (!switcher.open) return;
      const target = search() || links().find((a) => a.ariaCurrent === "page") || links()[0];
      target?.focus();
    });

    switcher.querySelector("summary").addEventListener("keydown", (event) => {
      if (event.key !== "ArrowDown" || switcher.open) return;
      event.preventDefault();
      switcher.open = true;
    });

    switcher.addEventListener("keydown", (event) => {
      const items = [search(), ...links()].filter(Boolean);
      const index = items.indexOf(document.activeElement);
      if (index === -1) return;
      if (event.key === "Enter" && document.activeElement === search()) {
        event.preventDefault();
        links()[0]?.click();
        return;
      }
      const moves = { ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: items.length - 1 };
      if (!(event.key in moves)) return;
      // Home/End keep their text meaning inside the search box.
      if (document.activeElement === search() && (event.key === "Home" || event.key === "End")) return;
      event.preventDefault();
      items[(moves[event.key] + items.length) % items.length].focus();
    });

    switcher.addEventListener("focusout", (event) => {
      if (event.relatedTarget && !switcher.contains(event.relatedTarget)) switcher.open = false;
    });
  }
})();
