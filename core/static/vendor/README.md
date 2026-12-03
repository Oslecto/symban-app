# Vendored static files

Third-party files the app serves itself instead of loading them from a CDN
(K90.1). They are byte-for-byte copies: never edit them; to upgrade, download
the new version, update the table and the `<script>`/`<link>` in
`core/templates/base.html`. `core/test_vendored_assets.py` fails when a file and
its recorded sha256 disagree, or when a `.js`/`.woff2` here is missing from the
table. `scripts/check_static_js.py` skips this folder: the files are not ours.

- **htmx 2.0.3** (0BSD): the file unpkg served for `https://unpkg.com/htmx.org@2.0.3`
  (a redirect to `dist/htmx.min.js`); the same bytes as `package/dist/htmx.min.js`
  in the npm tarball `htmx.org-2.0.3.tgz`.
- **Inter** (SIL Open Font License 1.1; `inter/OFL.txt` is the project's `LICENSE.txt` at tag v4.1, https://github.com/rsms/inter): the woff2 files Google
  Fonts served on 2026-11-27 for
  `https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap`
  (Inter v20 on fonts.gstatic.com, one variable file per script);
  `inter/inter.css` repeats Google's `@font-face` rules with local URLs.

| File | Source | sha256 |
| --- | --- | --- |
| `htmx/htmx.min.js` | https://unpkg.com/htmx.org@2.0.3/dist/htmx.min.js | `491955cd1810747d7d7b9ccb936400afb760e06d25d53e4572b64b6563b2784e` |
| `inter/inter-cyrillic-ext.woff2` | https://fonts.gstatic.com/s/inter/v20/UcC73FwrK3iLTeHuS_nVMrMxCp50SjIa2JL7W0Q5n-wU.woff2 | `fccca918fea40089dacadc7045861314d1a6bc91f1f323cc1eeb22ebcdb321b5` |
| `inter/inter-cyrillic.woff2` | https://fonts.gstatic.com/s/inter/v20/UcC73FwrK3iLTeHuS_nVMrMxCp50SjIa0ZL7W0Q5n-wU.woff2 | `aebf2ab4a4ce6810d73c1ac7be7cafb4e5ec4cee2d6db5fb3e09691747ec4bd6` |
| `inter/inter-greek-ext.woff2` | https://fonts.gstatic.com/s/inter/v20/UcC73FwrK3iLTeHuS_nVMrMxCp50SjIa2ZL7W0Q5n-wU.woff2 | `a2e2c783ca6f9c20486e81e72a279203e86730bbf8f01ff6a5ee9dbd09e1c271` |
| `inter/inter-greek.woff2` | https://fonts.gstatic.com/s/inter/v20/UcC73FwrK3iLTeHuS_nVMrMxCp50SjIa1pL7W0Q5n-wU.woff2 | `46dd4cdca58c26ae87cc6927657bf83b2e8abfc39ffd0ab176e301a8d28d22bf` |
| `inter/inter-vietnamese.woff2` | https://fonts.gstatic.com/s/inter/v20/UcC73FwrK3iLTeHuS_nVMrMxCp50SjIa2pL7W0Q5n-wU.woff2 | `8db00ff46c67b22cda8bed865acf7077651cac8d2841d5b40980556b48961931` |
| `inter/inter-latin-ext.woff2` | https://fonts.gstatic.com/s/inter/v20/UcC73FwrK3iLTeHuS_nVMrMxCp50SjIa25L7W0Q5n-wU.woff2 | `a28eb6d3ccb534ae0c94ca999371df024aab60b08c3c8a5720ee9e32fa0faaa2` |
| `inter/inter-latin.woff2` | https://fonts.gstatic.com/s/inter/v20/UcC73FwrK3iLTeHuS_nVMrMxCp50SjIa1ZL7W0Q5nw.woff2 | `c940764593d0fe5d596be327ca7558855e018039fb78509aa21921fd3644c3e4` |
