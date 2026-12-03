// Account menu theme picker (K50): System / Light / Dark radios. Saving and
// applying the choice is window.setTheme / window.savedTheme, from the inline
// script in base.html's <head>, which also applies it before the first paint.
(function () {
  "use strict";
  const RADIOS = '[data-theme-picker] input[name="theme"]';

  function sync() {
    const current = window.savedTheme();
    document.querySelectorAll(RADIOS).forEach((radio) => {
      radio.checked = radio.value === current;
    });
  }

  document.addEventListener("change", (event) => {
    if (event.target.matches(RADIOS)) window.setTheme(event.target.value);
  });
  // Another tab changed it: base.html re-applies the theme, this the radios.
  window.addEventListener("storage", sync);
  sync();
})();
