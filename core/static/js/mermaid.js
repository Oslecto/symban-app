// Mermaid diagrams in rendered Markdown (K356).
//
// The server (core/rich_text.py) marks a ```mermaid fence as
// <pre class="md-mermaid"> with its text escaped: without JS, or when the
// library does not load, the code shows as any code block. Here, only when
// such a block is on the page, the pinned library is imported (lazily: most
// pages have none) and each block becomes its SVG, drawn with the board's
// theme tokens. securityLevel "strict": no click callbacks, and the library
// sanitizes its own output (no script runs from a label).
//
// Runs on load, on htmx:load (content htmx swaps in) and through
// window.drawDiagrams(root) for content set by fetch (the attachment viewer).
// The theme toggle redraws every diagram from the source kept in data-source.
(function () {
  "use strict";
  const LIBRARY = "https://unpkg.com/mermaid@12.3.0/dist/mermaid.esm.min.mjs";
  const FAILED = "Couldn't draw this diagram.";
  // Every diagram keeps its natural size and scrolls inside its box, instead
  // of shrinking to unreadable at 360px.
  const DIAGRAMS = [
    "flowchart", "sequence", "class", "state", "er", "gantt", "journey", "pie",
    "mindmap", "timeline", "gitGraph", "requirement", "quadrantChart", "xyChart",
    "sankey", "block", "architecture", "c4",
  ];

  let library = null;
  let nextId = 0;

  function load() {
    library ??= import(LIBRARY).then((module) => module.default);
    return library;
  }

  function token(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function config() {
    // htmlLabels true (K361): only HTML labels wrap a long label inside its
    // box and keep a label like "1. Start" (SVG text reads it as a Markdown
    // list and drops it). An HTML label may hold an <img> or a url() that
    // the browser fetches while the library draws, before any cleanup could
    // run: the page's Content-Security-Policy (img-src 'self' data: blob:,
    // config/settings/base.py) is what stops it.
    const sizes = Object.fromEntries(
      DIAGRAMS.map((name) => [name, { useMaxWidth: false, htmlLabels: true }]),
    );
    return {
      startOnLoad: false,
      securityLevel: "strict",
      suppressErrorRendering: true,
      htmlLabels: true,
      // Keys a `%%{init}%%` directive in the diagram text may not change (the
      // library drops them at any depth): its own defaults, plus the label mode
      // set above, CSS that could bring a url(...) from elsewhere, and the
      // theme the tokens set.
      secure: [
        "secure", "securityLevel", "startOnLoad", "maxTextSize", "suppressErrorRendering",
        "maxEdges", "htmlLabels", "themeCSS", "themeVariables", "fontFamily", "altFontFamily",
      ],
      theme: "base",
      themeVariables: {
        darkMode: document.documentElement.dataset.theme === "dark",
        background: token("--surface-2"),
        primaryColor: token("--surface"),
        primaryTextColor: token("--text"),
        primaryBorderColor: token("--border-strong"),
        secondaryColor: token("--surface-2"),
        tertiaryColor: token("--surface"),
        lineColor: token("--text-2"),
        textColor: token("--text"),
        fontFamily: token("--font"),
      },
      ...sizes,
    };
  }

  async function svgOf(mermaid, source) {
    await mermaid.parse(source);
    nextId += 1;
    const { svg } = await mermaid.render(`md-mermaid-${nextId}`, source);
    return svg;
  }

  function figure(source, svg) {
    const box = document.createElement("div");
    box.className = "md-mermaid-figure";
    box.tabIndex = 0;
    box.setAttribute("role", "region");
    box.setAttribute("aria-label", "Diagram");
    box.dataset.source = source;
    box.innerHTML = svg; // the library's own sanitized SVG (securityLevel strict)
    return box;
  }

  function failed(block) {
    const note = document.createElement("p");
    note.className = "md-mermaid-error";
    note.textContent = FAILED;
    block.before(note);
  }

  async function drawBlock(mermaid, block) {
    const source = block.textContent;
    try {
      block.replaceWith(figure(source, await svgOf(mermaid, source)));
    } catch (error) {
      // One bad diagram keeps its code; the others still draw.
      block.dataset.mermaid = "failed";
      failed(block);
    }
  }

  async function redraw(mermaid, box) {
    try {
      box.innerHTML = await svgOf(mermaid, box.dataset.source);
    } catch (error) {
      // It drew before with the same source: keep the old picture.
    }
  }

  // One run at a time: the library's render is not meant to overlap.
  let queue = Promise.resolve();

  function enqueue(work) {
    queue = queue.then(work, work);
    return queue;
  }

  function draw(root) {
    const scope = root instanceof Element || root instanceof Document ? root : document;
    const blocks = [...scope.querySelectorAll("pre.md-mermaid:not([data-mermaid])")];
    if (scope instanceof Element && scope.matches("pre.md-mermaid:not([data-mermaid])")) {
      blocks.push(scope);
    }
    if (!blocks.length) return Promise.resolve();
    blocks.forEach((block) => (block.dataset.mermaid = "pending"));
    return enqueue(async () => {
      let mermaid;
      try {
        mermaid = await load();
      } catch (error) {
        // Offline or blocked: the code blocks stay as they are.
        library = null;
        blocks.forEach((block) => delete block.dataset.mermaid);
        return;
      }
      mermaid.initialize(config());
      for (const block of blocks) {
        if (block.isConnected) await drawBlock(mermaid, block);
      }
    });
  }

  function redrawAll() {
    const boxes = [...document.querySelectorAll(".md-mermaid-figure[data-source]")];
    if (!boxes.length) return;
    enqueue(async () => {
      const mermaid = await load();
      mermaid.initialize(config());
      for (const box of boxes) await redraw(mermaid, box);
    });
  }

  window.drawDiagrams = draw;
  draw(document);
  document.addEventListener("htmx:load", (event) => draw(event.detail.elt));
  new MutationObserver(redrawAll).observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["data-theme"],
  });
})();
