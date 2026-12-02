# Design

Facts from `app/templates` and `app/static`; keep new UI consistent with them.

- **Stack:** server-rendered Jinja, plain HTML forms. No JS frameworks, no CSS frameworks. Small vanilla scripts only (`app/static/*.js`).
- **Tokens:** CSS custom properties in `app/templates/_theme.html`. Colors: `--bg --fg --muted --link --accent --surface --surface-2 --control --border --hairline --head --hover --selected`, state tints `--ok-* --err-* --warn-*`, pill hues `--p-blue ... --p-pink`. One accent color. Never hard-code a color; use a token.
- **Themes:** dark by default; `theme` cookie `light` or `auto` (follows the OS). Both palettes are defined in `_theme.html`; change both together and keep text contrast readable in each.
- **Components:** shared CSS in `_ui.html`, macros in `_macros.html`. `.card` (surface, 1px border, 12px radius), buttons (`button`, `.button`; `.primary` for the single main action, `.danger` for destructive, `.link` for inline), status `.pill` (colored dot plus label from the `--p-*` hues; `.dim`, `.warranty` variants), segmented `.seg` controls.
- **Motion:** short press feedback (`scale(.97)` on active); disabled when `prefers-reduced-motion` is set.
- **Rules:** every page route requires login; tables and filters share `app.filters.DeviceFilter`; no personal data in URLs or titles.
- **Does not apply:** Astro, lint-design rules, `src/`/`public/`, the Cloudflare gate.
