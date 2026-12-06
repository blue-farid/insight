# Insight

A personal finance tracker for holdings priced in **Toman**: gold, coins, silver, copper,
crypto, exchange-traded funds, cash and cars. It fetches live prices from Iranian market
sources, values your portfolio, keeps a daily price history, and plans rebalancing.

Insight is built entirely on the **Django admin**. There is no separate frontend. It runs
as a normal Django site on your computer, or as a standalone **Android app** (packaged with
BeeWare Briefcase) that runs Django on the phone itself.

The latest Android build is on the [Releases](https://github.com/blue-farid/insight/releases) page.

---

## Contents

- [Features](#features)
- [Supported item types and price sources](#supported-item-types-and-price-sources)
- [Quick start (desktop / dev server)](#quick-start-desktop--dev-server)
- [Using Insight](#using-insight)
- [Scheduled price updates](#scheduled-price-updates)
- [Rebalance planner](#rebalance-planner)
- [Cloud sync (Cloudflare Workers KV)](#cloud-sync-cloudflare-workers-kv)
- [Export / import](#export--import)
- [Android app](#android-app)
- [Configuration](#configuration)
- [Project layout](#project-layout)
- [Extending: adding a new item type](#extending-adding-a-new-item-type)
- [Security notes](#security-notes)

---

## Features

- **Holdings with live prices.** Each item has a type (which decides where its price comes
  from), a `factor` (unit conversion, e.g. grams or purity) and a `stock` (quantity). Its
  value is `price × factor × stock`, stored in Toman.
- **Update all prices** in one click, or on a 6-hour schedule.
- **Toman / USDT toggle** on every page, using the latest stored USDT rate.
- **Totals and charts.** Sum of all items, sum of a selection, breakdown by category
  (Golds, Crypto, Silver, Copper, Cash, Car…), with variants that leave out the car and
  blocked holdings.
- **Price history.** One value per item per day, with a graph.
- **Total snapshots.** Save the portfolio total (in Toman and USDT) at any moment and
  compare two snapshots.
- **What-if buys.** Add hypothetical purchases on the totals page to see the new allocation.
  Nothing is written to the database.
- **Blocked holdings.** Mark part of an item as locked (by factor or stock). It still counts
  in totals, but the rebalance planner never sells it.
- **Rebalance planner.** Set target percentages per category or type and get a buy/sell
  plan. Plans are bookmarkable and can be saved.
- **Used-car valuation.** A car's price is the zero-km market price from bama.ir, discounted
  by its own mileage and depreciation settings.
- **Cloud sync** of the whole database between devices, through your own free Cloudflare
  account.
- **JSON export / import** of items, price history and USDT rates.
- **Light and dark theme**, following the admin's theme toggle.

## Supported item types and price sources

| Category | Item types | Price source |
|---|---|---|
| Golds | Gold 18k, Gold 24k, Emami / Bahar / Nim / Rob coins, Parsian 100 / 400 coins | [nerkh.io](https://nerkh.io) |
| Golds | Tether Gold (XAUT) | [Tabdeal](https://tabdeal.org) |
| Golds | Ayar fund (عیار) | Mofid |
| Golds | Alton (آلتون), Nab (ناب) funds | TSETMC closing price |
| Crypto | Bitcoin, Toncoin | Tabdeal |
| Not Rial Money | Tether (USDT) | Tabdeal |
| Silver | Silver | [Charisma](https://charisma.ir/plans/silver) silver plan |
| Silver | Simin fund (سیمین) | TSETMC closing price |
| Copper | Copper | [Charisma](https://charisma.ir/plans/copper) copper plan |
| Copper | Mesgun fund (مسگون) | TSETMC closing price |
| Car | Peugeot 207 AT TU5P 1404 | [bama.ir](https://bama.ir), adjusted for mileage |
| Car / Cash / Unknown | Car, Toman, Unknown | Manual (you set the value) |

Prices that a source reports in Rial are converted to Toman. Charisma prices are read
from the public plan pages, with Charisma's API as a fallback.

## Quick start (desktop / dev server)

Requires **Python 3.12+**.

```bash
git clone https://github.com/blue-farid/insight.git
cd insight
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Open <http://127.0.0.1:8000/admin/>, log in, and go to **Finance → Items**.

Items belong to the logged-in user, so each user sees only their own portfolio.

## Using Insight

1. **Add items** (Finance → Items → Add). Pick a type, then set `factor` and `stock` so that
   `price × factor × stock` is what the holding is worth. For example, 232.2 g of silver on
   the silver plan is factor `232.228`, stock `1`.
2. Press **↻ Update all prices**. It fetches every item's price, updates its value, saves
   today's USDT rate and records today's price history.
3. Use the toolbar pages:
   - **Sum last prices**: the total and per-category charts, plus the what-if form.
   - **Price history graph**: each item's value over time.
   - **Rebalance**: the planner (see below).
   - **💾 Save total**: saves a total snapshot. Compare two under Finance → Total snapshots.
   - **🔄 Sync**: cloud sync (see below).
4. Select items on the list for actions: recalculate value, sum the selection, rebalance by
   selling from them, or export them as JSON.

## Scheduled price updates

The same update (USDT rate, every item's value, today's price history) can run on its own:

```bash
# Once (e.g. from cron)
python manage.py run_finance_updates

# Every 6 hours, as a long-running process (APScheduler)
python manage.py runapscheduler
```

Example crontab line, every 6 hours:

```cron
0 */6 * * * cd /path/to/insight && .venv/bin/python manage.py run_finance_updates
```

## Rebalance planner

Give target percentages per category (e.g. Golds 50%, Silver 20%) or per item type and get
a buy/sell plan, with each category's share before and after. Three modes:

- **Fresh money** (no items selected as sources): you add outside money. Nothing is sold.
  Leftover money lands in Cash. A target can still go down, because the other groups grow
  around it.
- **Sell sources** (items ticked as sources): the total stays the same. The ticked items are
  sold in proportion to their value and the money buys the under-target groups.
- **Transform**: the total stays the same, and the targets decide what to sell. Every group
  above its target is sold down to it, and the money buys the groups below theirs.

Items can be excluded from a plan (e.g. a car you'd never sell), and blocked parts of
holdings are never sold. The whole form lives in the URL, so plans are bookmarkable.
**Save plan** stores one to re-run later on current prices. Submitting with no targets
just shows the current allocation.

## Cloud sync (Cloudflare Workers KV)

Sync copies the whole database between your devices (e.g. laptop and phone) through a
Workers KV namespace in **your own Cloudflare account**. It runs on Cloudflare's free plan
and needs no payment method. The app ships no account, key or token.

Setup:

1. Press **🔄 Sync**. On first use it opens the sync settings.
2. Press **Open Cloudflare**. It opens Cloudflare's token page with the right permissions
   already filled in (Workers KV Storage: edit, Account Settings: read). Create the token.
3. Paste the token into Insight. It finds your account and creates the `insight-sync`
   namespace if needed.

After that, one **Sync** button picks the direction:

- Only this device changed → **push**.
- Only the cloud copy changed → **pull**. The local database is backed up to
  `sync-backups/` first, and the last 5 backups are kept.
- Both changed → a conflict page lets you choose.

"Changed" means your own data (items, snapshots, saved plans), not price updates. So
fetching prices on two devices doesn't cause a conflict. KV can take about a minute to
show a new value everywhere, and a value can be at most 25 MiB.

The token and sync state are stored in `sync.json` (file mode 600, git-ignored), never in
the database.

## Export / import

- **Export JSON** (all items, or just the selected ones) writes items, price history and
  USDT rates to one versioned JSON file.
- **Import JSON** loads such a file into the *current* user's account.
- Total snapshots and saved plans are not in the JSON export yet. Cloud sync, or copying
  the SQLite file, carries everything.

On Android, **Import database…** / **Export database…** in the app menu swap the whole
SQLite file in or out.

## Android app

Download the APK from [Releases](https://github.com/blue-farid/insight/releases) and install
it. Allow installs from unknown sources if Android asks. Installing a newer APK over an older
one keeps your data.

The app runs Django inside the phone and shows the admin in a WebView. You are logged in
automatically as a single local user, so there is no password. Links to other sites open in
the phone's browser.

### Building it yourself

Requires [BeeWare Briefcase](https://briefcase.readthedocs.io/). The first build downloads
the Android SDK and a JDK.

```bash
pip install briefcase
briefcase create android      # first time only
briefcase build android -u    # -u copies in the current source code
```

The APK is written to `build/insightapp/android/gradle/app/build/outputs/apk/debug/app-debug.apk`.

**Version bumps:** change `version` in `pyproject.toml`. Briefcase writes the version into
the generated Android project only when it first creates it. So after a bump, either run
`briefcase create android` again, or edit `versionName` and `versionCode` in
`build/insightapp/android/gradle/app/build.gradle` (`0.2.2` → `20200`).

To try the packaged app on desktop: `briefcase dev`.

## Configuration

Environment variables, read in `insight/settings.py`:

| Variable | Default | Meaning |
|---|---|---|
| `INSIGHT_DATA_DIR` | project folder | Where `db.sqlite3`, `sync.json` and `sync-backups/` live |
| `INSIGHT_DEBUG` | `1` | Django `DEBUG`. Set to `0` for anything but local use |
| `INSIGHT_AUTO_LOGIN` | off | `1` logs every request in as the single local user (used by the packaged app) |

The database is SQLite. Times are stored in UTC.

## Project layout

```
finance/                    Core app: all the logic
  admin.py                  Admin views, actions, custom URLs, category groups
  models.py                 Item, PriceHistory, UsdtTomanRate, TotalSnapshot, SavedPlan
  enums.py                  ItemType
  price_fetchers/           One fetcher per source; registry.py maps type → fetcher
  services/
    price_service.py        get_current_price() / get_final_price()
    update_jobs.py          The scheduled update jobs
    rebalance.py            The rebalance planner (pure logic, no Django)
    db_sync.py              Cloudflare KV sync
  export_import.py          JSON export / import
  management/commands/      run_finance_updates, runapscheduler
  templates/admin/finance/  Admin page templates
  templatetags/             |currency filter
users/                      Custom user model
insight/                    Django project settings, URLs, auto-login middleware
insightapp/                 Briefcase app: Toga WebView + in-process Django server
pyproject.toml              Briefcase packaging config and app version
```

## Extending: adding a new item type

1. Add the type to `ItemType` in `finance/enums.py`, then run
   `python manage.py makemigrations && python manage.py migrate`.
2. Write a fetcher in `finance/price_fetchers/` that subclasses `BasePriceFetcher` and
   implements `fetch_price()` (returning Toman) and `url`.
3. Register it in `finance/price_fetchers/registry.py`.
4. Add the type to a category in `CATEGORY_GROUPS` at the top of `finance/admin.py`.

## Security notes

Insight is meant for personal, local use. The settings ship with a development
`SECRET_KEY`, `DEBUG` on and `ALLOWED_HOSTS = ['*']`. Don't expose it to the internet
as is. If you host it, set your own secret key, turn `DEBUG` off and restrict the
allowed hosts.

## License

[MIT](LICENSE) © 2026 Farid Masjedi
