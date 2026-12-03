// The htmx error toast's rules (K214.2, D4). The DOM wiring is proved in a
// browser; these are the words by status, who already says it and where the
// toast goes.
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const errors = require("./htmx_errors.js");

// A fake element: `closest` answers for the selectors it is inside of.
function element(insideOf = [], id = "") {
  return {
    id,
    closest: (selector) =>
      selector.split(",").some((one) => insideOf.includes(one.trim())) ? {} : null,
  };
}

function detail({ elt = element(), target = element(), requester } = {}) {
  return { elt, target, requestConfig: { elt: requester ?? elt } };
}

describe("htmx error toast", () => {
  it("says the card is gone, with Refresh board, on 404 and 403", () => {
    const gone = { text: "This card is no longer available.", refresh: true };
    assert.deepEqual(errors.messageFor(404), gone);
    assert.deepEqual(errors.messageFor(403), gone);
  });

  it("says it failed on our side on any other error", () => {
    const ours = { text: "Something went wrong on our side. Try again.", refresh: false };
    assert.deepEqual(errors.messageFor(500), ours);
    assert.deepEqual(errors.messageFor(503), ours);
    assert.deepEqual(errors.messageFor(400), ours);
  });

  it("says nothing for an answer that is not an error", () => {
    assert.equal(errors.messageFor(200), null);
    assert.equal(errors.messageFor(0), null);
  });

  it("leaves a request with its own error handling alone", () => {
    for (const owner of ["form[data-send]", "form[data-inline-edit]", "form[data-field-form]", "#task-description-field"]) {
      assert.equal(errors.handledElsewhere(detail({ elt: element([owner]) })), true, owner);
    }
  });

  it("finds the sending form even when the answer targets another element", () => {
    const approve = element(["form[data-send]"]);
    assert.equal(errors.handledElsewhere(detail({ elt: element(), requester: approve })), true);
  });

  it("leaves opening a card in the modal to the modal", () => {
    assert.equal(errors.handledElsewhere(detail({ target: element([], "task-modal-slot") })), true);
  });

  it("toasts any other request", () => {
    assert.equal(errors.handledElsewhere(detail({ elt: element(["form[data-board-refresh]"]) })), false);
    assert.equal(errors.handledElsewhere({}), false);
  });

  it("puts the toast inside an open modal dialog, the only part of the page not inert", () => {
    const doc = page({ modal: true });
    const box = errors.toastHost(doc);
    assert.equal(box.parent, doc.modal);
    assert.equal(box.className, "modal-toasts");
    assert.equal(errors.toastHost(doc), box, "one box per dialog");
  });

  it("puts the toast in the page's #toasts with no modal open", () => {
    const doc = page({ modal: false });
    assert.equal(errors.toastHost(doc), doc.toasts);
  });

  it("refreshes to the board behind an open task modal, not to the card's own link", () => {
    const doc = page({ modal: true });
    doc.modal.dataset = { boardUrl: "/b/1/" };
    const here = { href: "http://x/b/1/t/7/?q=a", search: "?q=a" };
    assert.equal(errors.refreshUrl(doc, here), "/b/1/?q=a");
  });

  it("refreshes the page itself with no task modal open", () => {
    const here = { href: "http://x/b/1/?q=a", search: "?q=a" };
    assert.equal(errors.refreshUrl(page({ modal: false }), here), "http://x/b/1/?q=a");
    const other = page({ modal: true });
    other.modal.dataset = {};
    assert.equal(errors.refreshUrl(other, here), "http://x/b/1/?q=a");
  });
});

// A fake document: the page's #toasts and, open or not, a modal dialog.
function page({ modal }) {
  function node(parent = null) {
    const children = [];
    return {
      parent,
      children,
      className: "",
      setAttribute() {},
      append(child) {
        child.parent = this;
        children.push(child);
      },
      querySelector(selector) {
        return selector === ":scope > .modal-toasts"
          ? (children.find((c) => c.className === "modal-toasts") ?? null)
          : null;
      },
    };
  }
  const doc = {
    toasts: node(),
    modal: modal ? node() : null,
    getElementById: (id) => (id === "toasts" ? doc.toasts : null),
    querySelector: (selector) => (selector === "dialog:modal" ? doc.modal : null),
    createElement: () => node(),
  };
  return doc;
}
