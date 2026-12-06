# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Setup
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Run dev server
python manage.py runserver

# Migrations (after changing models)
python manage.py makemigrations
python manage.py migrate

# Django shell
python manage.py shell

# Fetch prices once and persist (USDT rate, every item's last_price, today's history)
python manage.py run_finance_updates

# Same thing on a 6-hour schedule, as a long-running process
python manage.py runapscheduler

# Create superuser (needed to access /admin/)
python manage.py createsuperuser
```

There are no tests in this project.

## Architecture

This is a **personal finance tracker** built entirely on the Django admin interface. There is no separate frontend — all UI is Django admin templates extending `admin/base_site.html`.

### Apps

- **`finance/`** — Core app. All significant logic lives here.
- **`users/`** — Thin custom user model only; no business logic.

### Data model

`Item` is the central model: each item is a financial holding with:
- `last_price` — stored total value **in Toman** (set by `recalculate_last_price` action: `price × factor × stock`)
- `factor` — multiplier for unit conversion (e.g. gold purity)
- `stock` — quantity held
- `type` — `ItemType` enum determining which price fetcher to use
- `blocked_factor` / `blocked_stock` — the locked part of the holding (either axis). The free
  part is `(factor - blocked_factor) × (stock - blocked_stock)`; `Item.free_fraction` /
  `blocked_value` derive from that. Blocking changes nothing else: blocked value still counts
  in totals and percentages everywhere, the rebalance planner just never sells it. Opt-outs:
  the planner's `?exclude_blocked=1` (planning on free-part copies from `_without_blocked`),
  and the extra last chart on sum-last-prices ("excluding Car and blocked").

`UsdtTomanRate` stores the latest 1 USDT = X Toman exchange rate (fetched on demand);
`get_latest_rate()` is what the currency toggle uses. Rows are appended, never updated.

`PriceHistory` is one row per (item, day) holding that day's `last_price`, unique on
`(date, item)`. It backs the price-history graph and is written by the update jobs and by the
"Save current prices" admin action.

`TotalSnapshot` is one row per press of "💾 Save total" (`save_total_view`, on the Items list
and every page toolbar): the sum of the user's `last_price` in Toman, the USDT rate at that
moment and the total in USDT. Read-only in the admin.
`SavedPlan` stores a rebalance plan as its query string —
opening it re-runs the plan on current values. Neither is in the JSON export yet.

Custom user model: `users.User` (`AUTH_USER_MODEL`). Items are per-user; DB is SQLite.

### Where logic lives

Almost all views, admin actions, and URLs are defined in **`finance/admin.py`**, not in `finance/views.py` (which is unused). Custom admin URLs are registered in `ItemAdmin.get_urls()`.

### Scheduled updates

`finance/services/update_jobs.py` holds the three jobs (USDT rate, all items' `last_price`,
today's `PriceHistory`) and `run_all_finance_updates()` which runs them and returns a counts
dict. Two entry points wrap that same function: the `run_finance_updates` management command
(for cron) and `runapscheduler` (a blocking APScheduler process, 6-hour interval, backed by
`django_apscheduler`). Put new periodic work in `update_jobs.py`, not in either command.

### Price fetching

`finance/price_fetchers/` contains fetcher classes (one per source: tabdeal, coin_emami, charisma, mofid, bama). `registry.py` maps each `ItemType` to its fetcher. `finance/services/price_service.py` is the public interface: `get_current_price(item_or_type)` and `get_final_price(item)`.

A fetcher may override `adjust_for_item(price, item)`; `get_current_price(item)` applies it
(not when given a bare `ItemType`). The bama fetcher reads a car's zero-km market price for one
model year from the page's `__NUXT_DATA__` and discounts it by the item's own car fields
(`used_car_price`): `mileage_km`, and percentages `used_base_drop_pct` (flat, once km > 0),
`used_drop_per_1000km_pct` and the cap `used_max_drop_pct`. All car types sit
in the "Car" category, which is what the "excluding Car" charts filter on.

To add support for a new item type: add the type to `enums.py`, write a fetcher in `price_fetchers/`, register it in `registry.py`.

### Export / import

`finance/export_import.py` serialises Items, PriceHistory and UsdtTomanRate to a single
versioned JSON blob (`EXPORT_VERSION`) and imports it for the *current* user. Bump
`EXPORT_VERSION` and handle the older shape on import when the format changes.

### Rebalance planner

`finance/services/rebalance.py` holds `build_rebalance_plan()` — pure, Django-free logic
(no model imports, no network) that turns target percentages into a buy/sell plan. The
admin view `rebalance_view` in `admin.py` collects the form and formats the result.

Two funding modes, chosen by whether the user checked any source items:

- **fresh_money** (no sources) — new outside money. A blank target means *don't care*, not
  *hold still*: money may be parked in untargeted groups, they just never get sold. So the new
  total is not pinned, it has floors — `V_g / p_g` for every target (nothing is sold, so no
  group can shrink) and `untargeted_value / (1 - P)` (untargeted groups can receive but not
  give). `new_total = max(...)` is the cheapest plan. Whatever isn't spent on a target is
  `spare_money`, which lands in Cash. This is what lets a target be *lowered* without
  selling — the group is diluted as the total grows.
- **sell_sources** (sources checked) — total stays fixed; sources are sold in proportion to
  their value. A source inside a target group shrinks that group, so the amount to move
  depends on itself; and a group already above target can't be bought down, so it contributes
  nothing. That makes the relation non-linear — it's solved by fixed-point iteration rather
  than a closed form, so an over-weight group can't cancel out an under-weight one. Lowering a
  group in this mode requires ticking its own items as sources.

- **transform** (no sources, `?transform=1`) — total stays fixed and the targets pick the
  sources: every targeted group above its target is sold down to it (pro rata across its
  items), and the proceeds buy the under-target groups. Excess proceeds become
  `spare_money` and land in the Cash category (`spare_category`); too little scales every buy down pro rata, with a warning.

Every plan also carries `plan.after` — each category's before/after value and share once the
plan is done (sells come off the item's category, a type target's buy lands in its category,
spare money, in any mode, is added to Cash).

The form submits by **GET**, so the whole request state (targets, sources, exclusions,
currency) lives in the query string: plans are bookmarkable, the currency toggle keeps the
plan, and ticking Exclude just reloads the page with the new URL. `rebalance_view` reads its
inputs from `request.POST if POST else request.GET`; ID params accept either repeated
(`?sources=1&sources=2`) or comma-separated (`?sources=1,2`) form.

Submitting with no targets is valid — it reports the current allocation
(`show_current_only`) rather than erroring.

Items can be **excluded** per-request (checkbox per item, or `?exclude=1,2`): an excluded item
is dropped from the portfolio before planning — out of the total, out of every percentage, and
not usable as a source. Intended for holdings you'd never actually trade, like a car.

`CATEGORY_GROUPS` (top of `finance/admin.py`) maps a category label to its list of
`ItemType`s; `CATEGORY_SLUGS` / the type-to-category reverse map are derived from it, so
adding a type to a category is a one-line change there. Targets may be per `ItemType` or per
category, but must not overlap — a
type target nested in a targeted category is rejected. Per-unit prices are derived from the
user's own holdings (`value / stock`), never fetched, so the page makes no network calls.

### What-if on Sum last prices

`sum_last_prices_view` takes repeated `wi_type` / `wi_amount` / `wi_cur` (toman|usdt) params,
zipped by position (`_parse_what_if`): hypothetical buys with *new outside money*, added on
top of the portfolio in memory only. Total grows by the amount; charts show the result, a
table shows each category before → after, and "Save total" is hidden so a fake total can't
be snapshotted. Nothing is written to the DB.

### Cloud sync (Cloudflare Workers KV)

`finance/services/db_sync.py` syncs the whole SQLite file with one value in a Workers KV
namespace (`insight-sync`); `sync_view` (the "🔄 Sync" button on the Items list and page
toolbars) and `sync_settings_view` are in `admin.py`. KV, not R2: KV is on the free Workers
plan with no payment method, R2 needs a card even for its free tier. One button picks the
direction: push if only this device changed since the last sync, pull if only the cloud
copy did (local copy backed up to `DATA_DIR/sync-backups/` first, last 5 kept), conflict
page if both did; a fresh device with no data of its own just pulls. "Changed" means the
`fingerprint()` of user-entered data (`FINGERPRINT_TABLES`: items minus `last_price`, total
snapshots, saved plans), not file bytes, so sessions, scheduler runs and price updates
don't count. The fingerprint, device, time and a random `version` (KV has no ETag) are
stored as the key's KV metadata. KV is eventually consistent (~60 s) and caps a value at
25 MiB. Credentials and sync state live in `DATA_DIR/sync.json` (mode 600, gitignored),
never in the DB, so a pull can't clobber them. Every user brings their **own** Cloudflare
account: never ship, hardcode or default any account ID, namespace or token (not in code,
settings, the APK or pyproject); an unconfigured app just sends Sync to the settings page.

Setup is one paste: "Open Cloudflare" opens `TOKEN_TEMPLATE_URL` (Cloudflare's documented
pre-filled token page: `workers_kv_storage` edit + `account_settings` read); the pasted
token goes to `connect_with_token()`, which finds the account and creates the namespace if
needed. The token is stored in sync.json, since KV is only reachable through the REST API
with it. Manual entry is still under "Advanced". In the packaged app,
`InsightApp._on_navigation` sends any non-127.0.0.1 link to the system browser. On Android
that is currently off: it needs `staticProxy("toga_android.widgets.internal.webview")` in
`build_gradle_extra_content` *and* `androidx.webkit:webkit` in `build_gradle_dependencies`
(the proxy without webkit crashes the app on launch), and Google's Maven repo is blocked
from the build machine. So on Android external links open inside the WebView.
All calls are plain `requests` against the REST API (no SDK, so nothing extra in the
Android build).

### Currency display pattern

All views use `_currency_context(request)` which reads `?currency=toman|usdt` from the query string and returns a `to_display(value_toman)` converter. Pass this context to templates — never convert currencies in templates directly. The `currency_label`, `toggle_url`, and `toggle_label` keys are also expected by sum/price templates.

### Templates

Located at `finance/templates/admin/finance/item/`. All extend `admin/base_site.html`. The `finance_format` template tag library (`finance/templatetags/finance_format.py`) provides the `|currency` filter for formatted number display.

Colours in templates must come from the admin's own CSS variables (`--body-fg`,
`--body-quiet-color`, `--darkened-bg`, `--hairline-color`, `--error-fg`) so pages follow the
active light/dark theme — never hardcode `#fff`/`#f5f5f5`/`#666`. Where a needed colour has no
admin variable, define one on `:root` and override it under both `html[data-theme="dark"]` and
`@media (prefers-color-scheme: dark) { html:not([data-theme="light"]) }`. Highlight tints are
translucent `rgba()` so one value works on either ground. Shared styles (`fx-*` classes: cards,
tables, stat tiles, toolbar) live in `admin/finance/_ui.html`, included via `{% block extrastyle %}`;
`_toolbar.html` (USDT rate + currency toggle) and `_back.html` are the shared page bits. Charts
call `fxChartTheme()` so Chart.js text follows the theme. Don't add an `<h1>{{ title }}</h1>` —
the admin base already renders the title.
