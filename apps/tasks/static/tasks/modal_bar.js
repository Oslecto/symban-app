// The task modal's close bar (K296, approved option A). The bar is sticky on
// top of the dialog, which keeps scrolling as a whole (the backdrop click,
// the attachment drop, the labels popover and the mentions all rely on
// that). This watches the modal's head (breadcrumb and title, which no swap
// replaces) and sets data-stuck on the dialog once it has scrolled under the
// bar: app.css then shows the bar's short title and its border. Without JS
// the bar still holds ×, only without the short title. tasks/modal.js calls
// watch() when it binds a dialog and the returned stop() when it closes.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.ModalBar = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  function watch(dialog, Observer = globalThis.IntersectionObserver) {
    const head = dialog.querySelector("[data-modal-head]");
    const bar = dialog.querySelector(".task-modal-bar");
    if (!head || !bar || !Observer) return () => {};
    // The root's top edge moved down by the bar: the head counts as gone as
    // soon as it is fully behind the bar, not at the dialog's edge.
    const observer = new Observer(
      (entries) => {
        for (const entry of entries) dialog.toggleAttribute("data-stuck", !entry.isIntersecting);
      },
      { root: dialog, rootMargin: `-${bar.offsetHeight}px 0px 0px 0px` },
    );
    observer.observe(head);
    return () => observer.disconnect();
  }

  return { watch };
});
