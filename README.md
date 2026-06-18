# idx-whale

Automated **bandarmology** — tracks whale / large-player activity on the Indonesia
Stock Exchange (IDX) by ingesting public signal sources daily:

1. **Foreign flow (NBSA)** — per-ticker net buy/sell by foreign investors,
   scored with z-scores and streak detection. This is the primary per-ticker
   whale signal (the realistic one available from public IDX data).
2. **Disclosure events** — insider / substantial shareholder ownership changes
   (IDX Form E013, parsed from PDFs via rule-based extraction)
3. **Market broker breadth** — market-wide per-broker trading totals, as a
   context layer (which firms were most active overall).

> **Why foreign flow, not per-broker?** Per-ticker per-broker buy/sell is not
> available from IDX's public API — `GetBrokerSummary` is market-wide with no
> buy/sell split and no per-ticker breakdown (that data lives behind paid IDX
> Data Services). Per-ticker **foreign** net flow, however, is published daily
> in `GetStockSummary` and is the strongest free proxy for large-player
> positioning. See `src/idx_whale/ingestion/broker_summary.py` for details.

Output is a Markdown digest, designed to be piped into a Telegram bot or
forwarded elsewhere without modification.

---

## Requirements

- Python 3.11+
- PostgreSQL (local or remote)
- [`uv`](https://docs.astral.sh/uv/) (recommended) or standard `pip`

---

## Setup

### 1. Clone and install

```bash
git clone <repo>
cd idx-whale

# with uv (recommended)
uv venv && source .venv/bin/activate
uv pip install -e ".[dev]"

# or with pip
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

### 2. Configure environment

```bash
cp .env.example .env
```

Edit `.env`:

```dotenv
DATABASE_URL=postgresql+psycopg2://user:pass@localhost:5432/idx_whale
PDF_DIR=./pdfs               # downloaded disclosure PDFs land here
IDX_REQUEST_DELAY=1.5        # polite delay between IDX requests (seconds)
BACKFILL_DAYS=20             # trading days to backfill on first run
```

### 3. Create the database

```bash
createdb idx_whale
# optionally run the plain SQL migration:
psql $DATABASE_URL -f migrations/001_initial_schema.sql
```

### 4. Initialise tables and seed the watchlist

```bash
idx-whale init
```

This creates all tables (idempotent) and syncs tickers from `watchlist.yaml`.

---

## Adding and configuring tickers

Edit `watchlist.yaml`:

```yaml
defaults:
  baseline_days: 20      # rolling window for broker z-score
  min_streak: 3          # minimum consecutive sessions before a signal fires

tickers:
  - ticker: BBCA
    name: Bank Central Asia Tbk

  - ticker: GOTO
    name: GoTo Gojek Tokopedia Tbk
    baseline_days: 10    # volatile stock — shorter window

  - ticker: BREN
    name: Barito Renewables Energy Tbk
    # If the ticker's disclosures are not on IDX central search,
    # point directly at the issuer's disclosure page:
    disclosure_source: https://www.bren.co.id/id/keterbukaan-informasi
```

After editing, run `idx-whale init` again to sync changes to the DB.

**Per-ticker overrides:**

| Field | Default | Effect |
|---|---|---|
| `baseline_days` | 20 | Days of history used for the rolling mean/std baseline |
| `min_streak` | 3 | Consecutive sessions a broker must net-buy/sell to trigger a signal |
| `disclosure_source` | `idx_central` | `idx_central` or a full issuer URL |

---

## Daily workflow

### Run today's ingestion

```bash
idx-whale ingest
```

This runs for all active tickers in the watchlist:
1. Fetches new disclosure PDFs from IDX (or issuer pages), deduplicates by SHA-256,
   extracts fields with pdfplumber, upserts to `disclosure_events`.
2. Fetches `GetStockSummary` **once** (one call returns all listed stocks) and
   upserts OHLCV to `price_daily` and foreign buy/sell to `foreign_flow_daily`
   for every watched ticker. This is also the primary price source.
3. Fetches `GetBrokerSummary` **once** for market-wide broker breadth,
   upserts to `market_broker_daily`.
4. Computes per-ticker NBSA z-scores and streaks into `foreign_flow_signals`.

**Options:**
```bash
idx-whale ingest --date 2024-01-15          # specific date
idx-whale ingest --ticker BBCA              # single ticker (disclosures + scoring scoped)
idx-whale ingest --skip-disclosures         # price + flow + breadth only
idx-whale ingest --skip-broker              # skip market breadth fetch
idx-whale ingest --skip-price               # disclosures + breadth only
```

### Backfill (first run)

```bash
idx-whale backfill
```

Loads the last `BACKFILL_DAYS` (default 20) trading days of broker + price data.
Already-loaded dates are skipped automatically. This gives the z-score baseline
enough history to produce meaningful signals from day one.

```bash
idx-whale backfill --days 40 --ticker BBCA   # custom range, single ticker
```

### Generate the digest

```bash
idx-whale report
```

Prints a Markdown daily digest to stdout. Pipe it wherever:

```bash
idx-whale report > digest.md
idx-whale report --date 2024-01-15            # specific date
idx-whale report --output digest.md           # write to file
```

### Check ingestion health

```bash
idx-whale status          # last 7 days
idx-whale status --days 30
```

---

## Adjusting thresholds

All thresholds can be overridden per-ticker in `watchlist.yaml`.

| Signal | What it means | How to tune |
|---|---|---|
| `baseline_days` | Rolling window for mean/std | Increase for smoother baseline; decrease for faster response |
| `min_streak` | Minimum consecutive sessions | Increase to reduce false positives on volatile stocks |
| z-score threshold | Hard-coded at ±1.5 in `signals/broker_scoring.py` | Edit `_classify_signals()` — the `1.5` and `-1.5` values |

---

## Running on a cron schedule

Add to your crontab (runs at 18:30 WIB = 11:30 UTC on weekdays):

```cron
30 11 * * 1-5  cd /path/to/idx-whale && /path/to/.venv/bin/idx-whale ingest >> logs/ingest.log 2>&1
35 11 * * 1-5  cd /path/to/idx-whale && /path/to/.venv/bin/idx-whale report > /tmp/digest.md 2>&1
```

IDX publishes broker summary data typically 30–60 minutes after market close (15:00–15:30 WIB).
Running at 17:00 WIB (10:00 UTC) is safer if you want same-day data.

---

## Data model overview

| Table | Contents |
|---|---|
| `watchlist` | Active tickers and per-ticker config |
| `disclosure_events` | E013 ownership changes with extracted fields + PDF path |
| `broker_daily` | Raw per-broker buy/sell volume and value |
| `broker_signals` | Computed z-scores, streaks, signal type per broker per day |
| `ticker_daily_flow` | Daily NBSA, top-5 concentration per ticker |
| `price_daily` | OHLCV from IDX or yfinance |
| `ingestion_runs` | Audit log of every ingestion attempt |

---

## Running the tests

```bash
pytest
pytest --cov=src/idx_whale --cov-report=term-missing
```

All tests are offline — HTTP and database calls are mocked.
No `.env` or live Postgres needed for `pytest`.

---

## Architecture notes

### Adding a new signal source (Phase 2+)

1. Create `src/idx_whale/ingestion/<new_source>.py`
2. Subclass `BaseIngester` and implement `ingest(ticker, dates) → list[IngestionResult]`
3. Add the new ingester call to `cli.py::ingest()`
4. Add any new tables to `migrations/`

Nothing else in the pipeline changes.

### Disclosure extraction

PDFs are parsed with **pdfplumber + regex** against the standard BAPEPAM Form E013
layout. All extracted fields have `ai_extracted = false`. The source PDF path and
URL are always stored, making every extraction auditable.

If IDX changes the form layout, update the patterns in
`src/idx_whale/extraction/pdf_parser.py`. The patterns are labelled and documented
inline.

### robots.txt note

`idx.co.id/robots.txt` returns 403 when accessed without browser headers. Based on
the legal convention that an inaccessible robots.txt is treated as unrestricted,
and given that this tool accesses only publicly-disclosed data with polite delays
(default 1.5 s between requests), the scraper is constructed to be respectful.
Adjust `IDX_REQUEST_DELAY` in `.env` to increase the delay if needed.

---

## Disclaimer

This tool processes publicly available IDX data for analytical purposes. Broker
signals are statistical, not advisory. Disclosure fields are extracted automatically
— always verify against the source PDF before acting on the information.
