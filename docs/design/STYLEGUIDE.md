# Symban — Styleguide

Light, Trello-like kanban where people and AI agents coordinate tasks. Live reference: [`styleguide.html`](styleguide.html) (open it in a browser).

> **Token source:** shipped tokens are [`core/static/css/tokens.css`](../../core/static/css/tokens.css) ([#4](https://github.com/Oslecto/symban-app/issues/4), variant B, plus the additions below). Django serves that file as `/static/css/tokens.css`. `styleguide.html` links it and defines no tokens of its own. Values in the tables below match that file.

Screenshots of the live page are in [`styleguide/`](styleguide/).

## Logo and favicon (K116)

The name is **Symban** (capital S) in the wordmark, titles and text; `symban.app` appears only as a URL.

| Part | Geometry (viewBox 32×32) | Fill |
|---|---|---|
| Square | `rect width=32 height=32 rx=9.33` | `--accent` |
| Person (dot) | `circle cx=10 cy=16 r=5` | `--accent-text` |
| Agent (rounded rectangle) | `rect x=17.5 y=11 width=9 height=10 rx=2.5` | `--accent-text` |

People are round and agents rounded squares, as in the avatars. In the app the wordmark is [`logo.html`](../../core/templates/core/includes/logo.html): a 24px inline SVG with the token classes, then "Symban". Below 640px the board's top bar shows only the mark (K82).

- **Favicon:** [`core/static/favicon.svg`](../../core/static/favicon.svg) repeats the mark in hex, in a single version (K275, the owner): the light-theme `#7c3aed` square edge to edge with the `#fff` symbols, in light and dark browsers alike, with no `prefers-color-scheme`. [`core/test_tokens.py`](../../core/test_tokens.py) keeps them equal to the light `--accent` / `--accent-text`. The in-app logo still follows the theme. [`core/static/apple-touch-icon.png`](../../core/static/apple-touch-icon.png) is 180×180, full bleed (iOS rounds the corners). No `.ico`.
- **Files for docs:** [`symban-mark.svg`](symban-mark.svg) (mark only), [`symban-wordmark-light.svg`](symban-wordmark-light.svg) and [`symban-wordmark-dark.svg`](symban-wordmark-dark.svg) (the text uses Inter, not outlines).
- **Contrast (non-text, at least 3:1):** mark on the square 5.70 (light) / 6.75 (dark); favicon square on the browser tab 4.35 (light tab `#dee1e6`) / 2.83 (dark tab `#202124`): below 3:1 on a dark tab, accepted in K275 because the white symbols carry the mark there (16:1 against the dark tab); the dark variant was dropped at the owner's request. Wordmark text 17.72 / 15.15.

## Tokens

### Colour (contrast measured with WCAG 2.1 relative luminance)

| Token | Value | Measured pairing | Ratio | AA |
|---|---|---|---|---|
| `--bg` | `#f7f7f8` | `--text` on it | 16.55 | Pass |
| `--surface` | `#fff` | `--text` on it | 17.72 | Pass |
| `--surface-2` | `#f1f1f3` | `--text` on it | 15.71 | Pass |
| `--border` | `#e4e4e8` | decorative only | 1.27 | n/a |
| `--border-strong` | `#c4c4cc` | on `--surface` | 1.73 | **Fail for UI (3:1)**: use only for decoration |
| `--border-input` | `#8a8a94` | on `--surface` | 3.42 | Pass (3:1) |
| `--text` | `#18181b` | on `--surface` | 17.72 | Pass |
| `--text-2` | `#52525b` | on `--surface` / `--surface-2` | 7.73 / 6.85 | Pass |
| `--text-3` | `#6b6b74` | on `--surface` / `--bg` / `--surface-2` | 5.28 / 4.93 / 4.68 | Pass |
| `--accent` | `#7c3aed` | on `--surface` / `--accent-soft` | 5.70 / 4.98 | Pass |
| `--accent-hover` | `#6d28d9` | white on it (primary hover) | 7.10 | Pass |
| `--accent-soft` | `#f3edff` | `--text` on it | 15.50 | Pass |
| `--accent-text` | `#fff` | on `--accent` | 5.70 | Pass |
| `--wait` | `#b45309` | on `--surface` / `--wait-soft`; white on it | 5.02 / 4.71 / 5.02 | Pass |
| `--wait-soft` | `#fff7e6` | background | n/a | n/a |
| `--wait-border` | `#f5c26b` | decorative | 1.54 | n/a |
| `--ok` | `#15803d` | on `--surface` / `--ok-soft` | 5.02 / 4.69 | Pass |
| `--err` | `#b91c1c` | on `--surface` / `--err-soft`; white on it | 6.47 / 5.91 / 6.47 | Pass |
| `--err-soft` | `#fef2f2` | background | n/a | n/a |
| `--ok-soft` | `#effaf2` | background | n/a | n/a |
| `--idle` | `#71717a` | on `--surface` | 4.83 | Pass |

### Agent colours (white initial on the fill)

| Token | Hex | White on it |
|---|---|---|
| `--agent-orange` | `#c2410c` | 5.18 Pass |
| `--agent-blue` | `#0369a1` | 5.93 Pass |
| `--agent-violet` | `#7c3aed` | 5.70 Pass |
| `--agent-green` | `#047857` | 5.48 Pass |
| `--agent-indigo` | `#4338ca` | 7.90 Pass |
| `--agent-olive` | `#4d7c0f` | 4.99 Pass |
| `--agent-pink` | `#be185d` | 6.04 Pass |
| `--agent-slate` | `#475569` | 7.58 Pass |

Agent text on its own 14% tint (the "Agent" tag) must use `color-mix(in srgb, var(--c) 80%, #000)`. The raw colour fails for orange (4.21), green (4.49) and olive (4.17). Darkened, the lowest ratio is 5.85.

### Status helpers (shipped)

`tokens.css` sets `--st` on these classes. The live page uses the same names. `.st-none` is demo-only (no shipped class for "no status"); it sets `--st` to `--border-strong`.

| Class | `--st` |
|---|---|
| `.st-working` | `var(--ok)` |
| `.st-stopped` | `var(--idle)` |
| `.st-error` | `var(--err)` |
| `.st-waiting` | `var(--wait)` |

### Type: Inter (`--font`), mono `--mono`

| Role | Size / weight |
|---|---|
| Page title | 20 / 700, −0.02em |
| Section / modal title | 16 / 700 |
| Card title | 13.5 / 600 |
| Body | 14 / 400, line-height 1.45 |
| Meta | 12.5 / 400, `--text-2` |
| Caption (caps) | 11 / 600, `--text-3`, +0.06em |
| Mono (URLs) | 12, `--mono` |

### Spacing, radius, shadow, focus

- Spacing: 4px grid, using 4 / 8 / 12 / 16 / 20 / 24. Card gap 8, column gap 12, page padding 20–24.
- Radius: `--radius-sm` 6 (buttons, inputs), `--radius` 10 (cards, menus), `--radius-lg` 14 (columns, modals), 99px pill (chips, badges).
- Shadow: `--shadow` for cards, `--shadow-lg` for menus, modals and toasts.
- Focus: `--focus` = `0 0 0 3px #fff, 0 0 0 5px var(--accent)` on `:focus-visible`. Text fields use an accent border plus an `--accent-soft` halo.

## Shipped tokens (added after variant B)

In `core/static/css/tokens.css`. They are not in the v6 prototype's `:root` block; `core/test_tokens.py` pins them on their own.

| Token | Value | Reason |
|---|---|---|
| `--border-input` | `#8a8a94` | Field border. `--border-strong` `#c4c4cc` on `--surface` (`#fff`) is 1.73:1, below the WCAG 3:1 minimum for UI boundaries. `#8a8a94` on white is 3.42:1. `--border-strong` stays decorative. |
| `--err-soft` | `#fef2f2` | Error surface (field halo, error badge, don't panel). `--err` on it is 5.91:1. The variant B file has `--err` and no soft pair, unlike `--wait-soft` / `--accent-soft`. |
| `--ok-soft` | `#effaf2` | Added-line surface of the playbook and role diff (K44). `--ok` on it is 4.69:1 and `--text` 16.6:1. Paired with a "+" and a screen-reader "Added": colour is never the only signal. |
| `--accent-hover` | `#6d28d9` | Primary button hover. White on it is 7.10:1. Replaces a `brightness-95` filter so the hover colour is a token. |
| `--agent-orange` | `#c2410c` | Agent identity fill. White initial is 5.18:1. Colour is identity, not status. |
| `--agent-blue` | `#0369a1` | Same. White initial is 5.93:1. |
| `--agent-violet` | `#7c3aed` | Same. White initial is 5.70:1. Same hex as `--accent`, named so an agent slot does not borrow the brand token. |
| `--agent-green` | `#047857` | Same. White initial is 5.48:1. |
| `--agent-indigo` | `#4338ca` | Same. White initial is 7.90:1. |
| `--agent-olive` | `#4d7c0f` | Same. White initial is 4.99:1. |
| `--agent-pink` | `#be185d` | Same. White initial is 6.04:1. |
| `--agent-slate` | `#475569` | Same. White initial is 7.58:1. |

## Components

| Component | States | Rule |
|---|---|---|
| Button: primary / secondary / ghost / danger / wait | default, hover, focus-visible, disabled | One primary per view. Use danger only for destructive confirms. Use wait only inside "Waiting on you". |
| Icon-only button | same | Needs `aria-label` and a hit area of at least 34px (28px for small). |
| Text input / textarea / select | default, hover, focus, disabled, error | Always a visible label. On error, set `aria-invalid` and `aria-describedby`, and show icon + text. Border is `--border-input`. |
| Inline-editable title | default, hover, editing, error | A button that swaps to an input. Enter saves, Esc cancels. **Board names are unique per workspace.** Error text: "A board with this name already exists". |
| Avatar (person) | n/a | Round, filled with `Person.color`, white initials. |
| Agent chip | working / stopped / error / none | Rounded square in the agent colour with a status dot and a text status. **One status per assigned agent**, so the card shows one chip per agent. |
| Status badge | none, working (`--ok`, pulse), stopped (`--idle`), error (`--err`) | Always dot + text. The pulse stops under `prefers-reduced-motion`. Shipped classes: `.st-working`, `.st-stopped`, `.st-error`. |
| "Waiting on you" banner | n/a | Amber tokens are only for human action. **At most one open approval per task.** |
| Global counter / board count | n/a | Pill in the top bar; `--wait` count in the board list, with an `aria-label` such as "2 waiting on you". |
| Task card | default, hover, focus, error | Title, meta, one mini chip per assignee, optional waiting box. In the error state the border turns red and error text is shown. The whole card is the title link (stretched link, `.card-link` in `core/static/css/app.css`): a click anywhere opens the task, inner controls sit above it, and the focus ring goes on the whole card. |
| Agents chip (top bar, K180, K336) | active, waiting, idle, off, dismissed | Always shown, next to "Waiting on you", with a `▾` (`aria-hidden`) after the label: it opens a popover. **Active** (agents attend the board): neutral (`--surface`, `--border`, `--text-2`), `--ok` dot with no pulse, "Agents ran 12 min ago" / "just now" / "3 h ago" (360px: "12 min" / "now" / "3 h"); the popover "Agents are running" has only **Keep it running**, no Dismiss. **Waiting / idle / off** (nobody attends it): amber (`--wait-soft` fill, `--wait-border` border, `--wait` text, dot and `▾`; off has a hollow dot), popover with Keep it running and Dismiss/Later. **Dismissed**: the chip stays, neutral with the same words, until the next episode. The time is formatted on the server and refreshed by `data-refresh-at`. A new state crossfades its words in 150 ms and moves its colours in 220 ms ease-out, never under `prefers-reduced-motion`. It is the board's only way to "Keep it running". |
| Column header | n/a | Name, count, optional sum, and an icon "+" labelled "Add task to {column}". |
| Board switcher | open, selected, hover | `aria-haspopup="listbox"`, `aria-expanded`, `aria-selected`. Shows a waiting count per board and ends with "+ New board". |
| Modal shell | n/a | `role="dialog"` with `aria-modal`, labelled by its title. Trap focus and return it to the trigger when closed. |
| Modal skeleton (K89.1) | loading, error, gone | The task modal opens on the click with the card's key and title and `--surface-2` bars in place of the content (`aria-busy`, "Loading task…" for screen readers). The bars pulse (`.skeleton-bar`, 1.2 s opacity), never under `prefers-reduced-motion`. Same shell and title classes as the real modal, so the title does not move when it loads. On failure: `role="alert"` "Couldn't load this task." and a focused **Try again**; a 404 says "This task is no longer available." with no retry. |
| Confirm (destructive) | n/a | `role="alertdialog"`. Name the object and the consequence. Label the danger button with the verb ("Delete board"). |
| Toast | info, error | `aria-live="polite"` (errors use `role="alert"`). Auto-dismiss after 5 s except errors. Offer Undo when possible. |
| Empty state | n/a | Say what goes here and give one primary action. |
| Timeline item | human, agent, superseded, system event | Agent bubbles are tinted and carry an "Agent" tag. When a new approval is requested, the previous one becomes **Superseded** (dashed, struck through, grey tag). |
| Copy field (MCP URL) | masked, revealed, copied | Masked by default. Reveal uses `aria-pressed`. Copy copies the real value and announces "Copied". |

## Do / Don't

**Agent colour**

- Do: use the colour only for the agent's avatar, chip tint and bubble tint. Show status with a dot plus text. Give agents on the same board distinct colours.
- Don't: use the colour to mean status (red/green), put coloured text on a coloured fill, or add hues outside the 8.

**Accessibility**

- Do: keep `--focus` on everything interactive, label icon buttons, pair every colour with text or an icon, respect reduced motion, and keep targets at 28px or more.
- Don't: use `--text-3` below 11px or on `--border` or darker, use placeholder text as the label, use "OK" on destructive confirms, or show field errors only in a toast.

## Contrast fixes applied

1. `--border-strong` (1.73:1) failed the 3:1 non-text rule as an input border. Inputs now use `--border-input: #8a8a94` (3.42:1), and `--border-strong` stays decorative.
2. Agent-coloured tag text on a 14% tint failed for orange, green and olive. It is now darkened with `color-mix(... 80%, #000)`, giving at least 5.85:1.

## Screenshots

- [`styleguide/foundations.png`](styleguide/foundations.png) — colour, type, spacing, focus
- [`styleguide/buttons-inputs.png`](styleguide/buttons-inputs.png) — buttons, fields, inline title
- [`styleguide/people-wait-card.png`](styleguide/people-wait-card.png) — avatars, waiting on you, cards
- [`styleguide/switcher-modal.png`](styleguide/switcher-modal.png) — board switcher and modals
- [`styleguide/toast-timeline-copy.png`](styleguide/toast-timeline-copy.png) — toast, timeline, copy field
- [`styleguide/mobile-360.png`](styleguide/mobile-360.png) — the page at 360px width
