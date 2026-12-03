// Which links in a card's text open the attachment viewer (K369): an
// uploaded image is `<a href="/files/<uuid>/<name>"><img></a>`
// (core/rich_text.py, _render_image); its preview is that path plus
// "/preview" and its id is the uuid, as in the attachments rail. The click
// wiring is proved in a browser (test_e2e_preview.py).
const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const viewer = require("./viewer.js");

const ID = "0b9f1c2e-3d4a-4b5c-8d6e-7f8091a2b3c4";

describe("attachment viewer", () => {
  it("previews an uploaded file's own path", () => {
    assert.deepEqual(viewer.previewOf(`/files/${ID}/shot.png`), {
      id: ID,
      url: `/files/${ID}/shot.png/preview`,
    });
    assert.deepEqual(viewer.previewOf(`/files/${ID}/my%20shot.png`), {
      id: ID,
      url: `/files/${ID}/my%20shot.png/preview`,
    });
  });

  it("leaves any other link alone", () => {
    for (const href of [
      null,
      "",
      "https://example.com/shot.png",
      `https://example.com/files/${ID}/shot.png`,
      "/files/shot.png",
      "/files/not-a-uuid/shot.png",
      `/files/${ID}/`,
      `/files/${ID}/..`,
      `/files/${ID}/shot.png?x=1`,
      `/files/${ID}/shot.png#top`,
      `/files/${ID}/shot.png/preview`,
      `/files/${ID.toUpperCase()}/shot.png`,
    ]) {
      assert.equal(viewer.previewOf(href), null, href);
    }
  });
});
