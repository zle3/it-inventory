# Design

Facts from `app/templates` and `app/static`; keep new UI consistent with them.

- **Stack:** server-rendered Jinja, plain HTML forms. No JS frameworks, no CSS frameworks. Small vanilla scripts only (`app/static/*.js`).
- **Tokens:** CSS custom properties in `app/templates/_theme.html`. Colors: `--bg --fg --muted --link --accent --surface --surface-2 --control --border --hairline --head --hover --selected`, state tints `--ok-* --err-* --warn-*`, pill hues `--p-blue ... --p-pink`. One accent color. Never hard-code a color; use a token.
- **Themes:** three, picked with the three buttons in the top bar: **Kotone** (default; the owner's palette `zli-ppr` from kotone-site `palettes/`: lavender-grey neutral, mauve accent, rose errors, dark), **Dark** and **Light** (the original palettes). `theme` cookie `dark` or `light`, absent = kotone (`app.web.current_theme`). All three palettes are in `_theme.html` with the same token names; change them together and keep text contrast at WCAG AA in each.
- **Platform and modules:** Kotone ITSM is one app with modules (IT Inventory, Tickets; later IPAM, racks, floor plans), registered in `app.web.MODULES` (name, home page, top-bar nav). The top bar shows "Kotone ITSM" plus the current module's name and that module's nav; the 9-dot button left of the brand (`_switcher.html`, a native `popover`, no script) switches modules. One login, one theme, one Settings page for all modules.
- **Data export:** `/reports/export.zip` (full view) carries every table as `tables/<table>.csv` plus `data.json` (`app.export`), so a new module's data is exportable with no extra code. Encrypted columns are decrypted there; only `admin_account` is left out.
- **Components:** shared CSS in `_ui.html`, macros in `_macros.html`. `.card` (surface, 1px border, 12px radius), buttons (`button`, `.button`; `.primary` for the single main action, `.danger` for destructive, `.link` for inline), status `.pill` (colored dot plus label from the `--p-*` hues; `.dim`, `.warranty` variants), segmented `.seg` controls.
- **Motion:** short press feedback (`scale(.97)` on active); disabled when `prefers-reduced-motion` is set.
- **Rules:** every page route requires login; tables and filters share `app.filters.DeviceFilter`; no personal data in URLs or titles.
- **Does not apply:** Astro, lint-design rules, `src/`/`public/`, the Cloudflare gate.
