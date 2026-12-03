# Approved v6 UI reference

This directory is the approved v6 UI reference for the Symban MVP (named kanban.ia at the time) ([epic #2](https://github.com/Oslecto/symban-app/issues/2)).

Open [`prototype-v6.html`](prototype-v6.html) in a browser. Screenshots of the same prototype:

- [`v6-en-board.png`](v6-en-board.png) — the board
- [`v6-en-switcher.png`](v6-en-switcher.png) — the board switcher
- [`v6-en-modal.png`](v6-en-modal.png) — the task modal
- [`v6-en-archived.png`](v6-en-archived.png) — the archived list for the current board (Restore puts a task back in its original column; see [#20](https://github.com/Oslecto/symban-app/issues/20))
- [`v6-en-mobile-360.png`](v6-en-mobile-360.png) — the header at 360px width (two rows; New task collapses to +)

Issues [#11](https://github.com/Oslecto/symban-app/issues/11), [#14](https://github.com/Oslecto/symban-app/issues/14), [#15](https://github.com/Oslecto/symban-app/issues/15), [#17](https://github.com/Oslecto/symban-app/issues/17), [#18](https://github.com/Oslecto/symban-app/issues/18), [#19](https://github.com/Oslecto/symban-app/issues/19), and [#21](https://github.com/Oslecto/symban-app/issues/21) reference these files.

## Component styleguide

Written rules: [`STYLEGUIDE.md`](STYLEGUIDE.md). Live page: [`styleguide.html`](styleguide.html) (open it in a browser). The page links the shipped tokens in [`core/static/css/tokens.css`](../../core/static/css/tokens.css) and defines no tokens of its own.

Screenshots of that page:

- [`styleguide/foundations.png`](styleguide/foundations.png) — colour, type, spacing, focus
- [`styleguide/buttons-inputs.png`](styleguide/buttons-inputs.png) — buttons, fields, inline title
- [`styleguide/people-wait-card.png`](styleguide/people-wait-card.png) — avatars, waiting on you, cards
- [`styleguide/switcher-modal.png`](styleguide/switcher-modal.png) — board switcher and modals
- [`styleguide/toast-timeline-copy.png`](styleguide/toast-timeline-copy.png) — toast, timeline, copy field
- [`styleguide/mobile-360.png`](styleguide/mobile-360.png) — the page at 360px width

Design tokens come from [#4](https://github.com/Oslecto/symban-app/issues/4) (variant B, `core/static/css/tokens.css`, served as `/static/css/tokens.css`). The prototype loads Inter from Google Fonts, which `--font` names.
