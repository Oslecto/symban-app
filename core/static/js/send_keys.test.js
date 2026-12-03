// The send shortcut's rules (K362, option A on request 368): which
// platform reads "⌘ Enter", which keys send. The page wiring (the hint in
// each box, posting with the keys) is proved in a browser by
// apps/tasks/test_e2e_send_keys.py.
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const sendKeys = require("./send_keys.js");

describe("isApple", () => {
  it("trusts userAgentData when the browser has it", () => {
    assert.equal(sendKeys.isApple({ userAgentData: { platform: "macOS" }, platform: "Win32" }), true);
    assert.equal(sendKeys.isApple({ userAgentData: { platform: "Windows" }, platform: "MacIntel" }), false);
  });

  it("falls back to navigator.platform (Firefox and Safari have no userAgentData)", () => {
    for (const platform of ["MacIntel", "iPhone", "iPad"]) {
      assert.equal(sendKeys.isApple({ platform, userAgent: "" }), true, platform);
    }
    for (const platform of ["Win32", "Linux x86_64", "Linux armv8l"]) {
      assert.equal(sendKeys.isApple({ platform, userAgent: "" }), false, platform);
    }
  });

  it("falls back to the user agent when the platform is blank", () => {
    const mac = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.5; rv:133.0) Gecko/20100101 Firefox/133.0";
    const windows = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36";
    assert.equal(sendKeys.isApple({ platform: "", userAgent: mac }), true);
    assert.equal(sendKeys.isApple({ platform: "", userAgent: windows }), false);
  });
});

describe("label", () => {
  it("names the key each platform presses", () => {
    assert.equal(sendKeys.label(true), "⌘ Enter");
    assert.equal(sendKeys.label(false), "Ctrl+Enter");
  });
});

describe("isSendKey", () => {
  const enter = { key: "Enter", ctrlKey: false, metaKey: false, shiftKey: false, isComposing: false };

  it("sends on Cmd+Enter and on Ctrl+Enter", () => {
    assert.equal(sendKeys.isSendKey({ ...enter, metaKey: true }), true);
    assert.equal(sendKeys.isSendKey({ ...enter, ctrlKey: true }), true);
  });

  it("keeps Enter and Shift+Enter as line breaks", () => {
    assert.equal(sendKeys.isSendKey(enter), false);
    assert.equal(sendKeys.isSendKey({ ...enter, shiftKey: true }), false);
  });

  it("ignores other keys and an Enter that ends an IME composition", () => {
    assert.equal(sendKeys.isSendKey({ ...enter, key: "a", metaKey: true }), false);
    assert.equal(sendKeys.isSendKey({ ...enter, metaKey: true, isComposing: true }), false);
  });

  it("sends once while the keys are held (the repeats are ignored)", () => {
    assert.equal(sendKeys.isSendKey({ ...enter, metaKey: true, repeat: true }), false);
    assert.equal(sendKeys.isSendKey({ ...enter, ctrlKey: true, repeat: true }), false);
  });
});
