// The board's search box (K443): the URL it asks for and when "/" is the
// shortcut. The swap itself is the server's (boards/test_board_search.py).
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const search = require("./board_search.js");

describe("board search URL", () => {
  it("adds the text to the plain board", () => {
    assert.equal(search.searchUrl("/b/1-x/", "", "al3"), "/b/1-x/?q=al3");
  });

  it("keeps the view and puts the text before the fields", () => {
    assert.equal(
      search.searchUrl("/b/1-x/", "?subtasks=hide&labels=3,1&f.pr=set", "deploy"),
      "/b/1-x/?subtasks=hide&labels=3,1&q=deploy&f.pr=set",
    );
  });

  it("replaces the old text and drops a blank one", () => {
    assert.equal(search.searchUrl("/b/1-x/", "?labels=2&q=old", "  "), "/b/1-x/?labels=2");
    assert.equal(search.searchUrl("/b/1-x/", "?q=old", " new "), "/b/1-x/?q=new");
  });

  it("encodes the text", () => {
    assert.equal(search.searchUrl("/b/1-x/", "", "a&b ç"), "/b/1-x/?q=a%26b+%C3%A7");
  });
});

describe("board search shortcut", () => {
  const at = (selector) => ({ closest: (s) => (s.split(", ").includes(selector) ? {} : null) });

  it("is off while typing in a field", () => {
    assert.equal(search.typing(at("textarea")), true);
    assert.equal(search.typing(at("input")), true);
  });

  it("is on elsewhere on the page", () => {
    assert.equal(search.typing(at("main")), false);
    assert.equal(search.typing(null), false);
  });
});
