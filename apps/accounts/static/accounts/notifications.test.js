// Account → Notifications (K232.1): what the section says in this browser,
// from the person's saved choice and the browser's own permission. The
// clicks (permission asked only then, the post, the sound) are proved in a
// browser.
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const notifications = require("./notifications.js");

const { deviceState } = notifications;

describe("deviceState", () => {
  it("is unsupported without the Notification API, whatever was saved", () => {
    assert.equal(deviceState({ on: true, supported: false, permission: "granted" }), "unsupported");
    assert.equal(deviceState({ on: false, supported: false, permission: "default" }), "unsupported");
  });

  it("is off while the person has not turned it on, whatever the browser allows", () => {
    assert.equal(deviceState({ on: false, supported: true, permission: "granted" }), "off");
    assert.equal(deviceState({ on: false, supported: true, permission: "denied" }), "off");
    assert.equal(deviceState({ on: false, supported: true, permission: "default" }), "off");
  });

  it("follows the browser's permission once it is on", () => {
    assert.equal(deviceState({ on: true, supported: true, permission: "granted" }), "on");
    assert.equal(deviceState({ on: true, supported: true, permission: "default" }), "pending");
    assert.equal(deviceState({ on: true, supported: true, permission: "denied" }), "blocked");
  });
});
