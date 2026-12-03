// The task modal's size choice (K388, option B on request 419): what is read
// from and written to the browser's storage, and the root attribute app.css
// sizes the dialog from. A fake storage and a fake <html> stand in for the
// browser; the size itself is proved by screenshots on the PR.
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const ModalSize = require("./modal_size.js");

function fakeStorage(initial = {}) {
  const items = new Map(Object.entries(initial));
  return {
    items,
    getItem: (key) => (items.has(key) ? items.get(key) : null),
    setItem: (key, value) => items.set(key, String(value)),
    removeItem: (key) => items.delete(key),
  };
}

const blocked = {
  getItem() {
    throw new Error("SecurityError");
  },
  setItem() {
    throw new Error("SecurityError");
  },
  removeItem() {
    throw new Error("SecurityError");
  },
};

function fakeRoot(size) {
  const attributes = new Map(size ? [["data-modal-size", size]] : []);
  return {
    attributes,
    getAttribute: (name) => (attributes.has(name) ? attributes.get(name) : null),
    setAttribute: (name, value) => attributes.set(name, value),
    removeAttribute: (name) => attributes.delete(name),
  };
}

describe("readSize", () => {
  it("is centered only when centered was saved", () => {
    assert.equal(ModalSize.readSize(fakeStorage({ "task-modal-size": "centered" })), "centered");
  });

  it("is full screen with nothing saved, an unknown value, no storage or a blocked one", () => {
    assert.equal(ModalSize.readSize(fakeStorage()), "full");
    assert.equal(ModalSize.readSize(fakeStorage({ "task-modal-size": "full" })), "full");
    assert.equal(ModalSize.readSize(fakeStorage({ "task-modal-size": "huge" })), "full");
    assert.equal(ModalSize.readSize(null), "full");
    assert.equal(ModalSize.readSize(blocked), "full");
  });
});

describe("saveSize", () => {
  it("writes centered and forgets the key for full screen", () => {
    const storage = fakeStorage();

    ModalSize.saveSize(storage, "centered");
    assert.deepEqual([...storage.items], [["task-modal-size", "centered"]]);

    ModalSize.saveSize(storage, "full");
    assert.deepEqual([...storage.items], []);
  });

  it("does not throw without storage or with a blocked one", () => {
    ModalSize.saveSize(null, "centered");
    ModalSize.saveSize(blocked, "centered");
    ModalSize.saveSize(blocked, "full");
  });
});

describe("apply", () => {
  it("marks the root centered from the saved choice, and clears it otherwise", () => {
    const root = fakeRoot();

    ModalSize.apply(root, fakeStorage({ "task-modal-size": "centered" }));
    assert.equal(root.getAttribute("data-modal-size"), "centered");

    ModalSize.apply(root, fakeStorage());
    assert.equal(root.getAttribute("data-modal-size"), null);
  });
});

describe("toggle", () => {
  it("goes centered from full screen and saves it", () => {
    const root = fakeRoot();
    const storage = fakeStorage();

    assert.equal(ModalSize.toggle(root, storage), "centered");

    assert.equal(root.getAttribute("data-modal-size"), "centered");
    assert.equal(storage.getItem("task-modal-size"), "centered");
  });

  it("goes back to full screen and forgets the key", () => {
    const root = fakeRoot("centered");
    const storage = fakeStorage({ "task-modal-size": "centered" });

    assert.equal(ModalSize.toggle(root, storage), "full");

    assert.equal(root.getAttribute("data-modal-size"), null);
    assert.equal(storage.getItem("task-modal-size"), null);
  });

  it("still switches this page when storage is blocked", () => {
    const root = fakeRoot();

    assert.equal(ModalSize.toggle(root, blocked), "centered");
    assert.equal(root.getAttribute("data-modal-size"), "centered");
    assert.equal(ModalSize.toggle(root, blocked), "full");
    assert.equal(root.getAttribute("data-modal-size"), null);
  });
});

describe("storageOf", () => {
  it("is the window's localStorage, or null when reading it throws", () => {
    const storage = fakeStorage();
    assert.equal(ModalSize.storageOf({ localStorage: storage }), storage);

    const locked = {
      get localStorage() {
        throw new Error("SecurityError");
      },
    };
    assert.equal(ModalSize.storageOf(locked), null);
  });
});
