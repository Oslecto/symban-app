// Tailwind 3 config for the CSS that scripts/tailwind.py builds into
// core/static/css/tailwind.css (K90.2). Until K90.2 this object sat inline in
// core/templates/base.html for the Play CDN, which generated classes from the
// live DOM; the build only sees what `content` lists, so it scans every file
// that can hold a class name: templates, the Python that renders HTML and the
// scripts that add classes. A class must appear whole in one of them
// ("bg-ok", never "bg-" + state): the scanner does not run code.
/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    "./apps/*/templates/**/*.{html,md,txt}",
    "./core/templates/**/*.{html,md,txt}",
    "./apps/**/*.py",
    "./core/**/*.py",
    "./apps/*/static/**/*.js",
    "./core/static/**/*.js",
    // Test code never renders a page; the image leaves it out too
    // (.dockerignore), so a local build and the image's build agree.
    "!./**/test_*.py",
    "!./**/conftest.py",
    "!./**/factories.py",
    "!./**/_*_helpers.py",
    "!./**/*.test.js",
    "!./core/static/vendor/**",
  ],
  theme: {
    extend: {
      fontFamily: { sans: "var(--font)", mono: "var(--mono)" },
      // The colors point at the CSS variables in core/static/css/tokens.css,
      // so the tokens stay the single source of truth (bg-accent, text-wait,
      // border-border...).
      colors: {
        bg: "var(--bg)",
        surface: { DEFAULT: "var(--surface)", 2: "var(--surface-2)" },
        border: { DEFAULT: "var(--border)", strong: "var(--border-strong)", input: "var(--border-input)" },
        text: { DEFAULT: "var(--text)", 2: "var(--text-2)", 3: "var(--text-3)" },
        accent: { DEFAULT: "var(--accent)", hover: "var(--accent-hover)", soft: "var(--accent-soft)", text: "var(--accent-text)" },
        wait: { DEFAULT: "var(--wait)", soft: "var(--wait-soft)", border: "var(--wait-border)", text: "var(--wait-text)" },
        ok: { DEFAULT: "var(--ok)", soft: "var(--ok-soft)", text: "var(--ok-text)" },
        err: { DEFAULT: "var(--err)", soft: "var(--err-soft)", text: "var(--err-text)" },
        idle: "var(--idle)",
      },
      // A bare `border` (and `ring-offset-*`) would take Tailwind's light gray
      // and white; these follow the theme.
      borderColor: { DEFAULT: "var(--border)" },
      ringOffsetColor: { DEFAULT: "var(--surface)" },
    },
  },
};
