// Account "Upload photo" (K219.3, accounts/_photo.html): choosing a file
// sends it at once, so the "Save photo" button is only for no-JS.
// A block with const functions only: classic scripts share one global scope.
(function () {
  "use strict";
  const form = document.querySelector("form[data-photo-form]");
  if (form) {
    form.querySelector("[data-photo-submit]").hidden = true;
    form.querySelector("[data-photo-input]").addEventListener("change", (event) => {
      if (event.target.files.length > 0) {
        form.requestSubmit();
      }
    });
  }
})();
