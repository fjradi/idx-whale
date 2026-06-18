-- IDX Whale Tracker – migration 002: foreign flow + market broker breadth
-- Run once: psql $DATABASE_URL -f migrations/002_foreign_flow_and_breadth.sql
--
-- Context: the original per-ticker broker buy/sell premise (broker_daily) is
-- unobtainable from IDX's public API — GetBrokerSummary is market-wide and
-- carries no buy/sell split, no stock code. Per-ticker foreign net flow
-- (NBSA) is publicly available via GetStockSummary and is now the primary
-- per-ticker whale signal. Market-wide broker totals are kept as a breadth
-- / context layer.
--
-- The legacy broker_daily / broker_signals tables are NOT dropped (kept for
-- migration reversibility) but are unused by the current ingest path.

-- ── Per-ticker foreign flow (primary signal source) ─────────────

CREATE TABLE IF NOT EXISTS foreign_flow_daily (
    id            SERIAL PRIMARY KEY,
    ticker        VARCHAR(10)   NOT NULL REFERENCES watchlist(ticker),
    trade_date    DATE          NOT NULL,

    foreign_buy   BIGINT,            -- shares bought by foreign investors
    foreign_sell  BIGINT,            -- shares sold by foreign investors
    nbsa          BIGINT,            -- net buy/sell asing = foreign_buy - foreign_sell

    created_at    TIMESTAMPTZ   NOT NULL DEFAULT NOW(),

    UNIQUE (ticker, trade_date)
);

CREATE INDEX IF NOT EXISTS ix_foreign_flow_ticker_date
    ON foreign_flow_daily (ticker, trade_date DESC);

-- ── Market-wide broker totals (breadth / context layer) ─────────
-- One row per (date, broker). GetBrokerSummary returns totals across the
-- whole market — there is no per-ticker split in the public API.

CREATE TABLE IF NOT EXISTS market_broker_daily (
    id            SERIAL PRIMARY KEY,
    trade_date    DATE          NOT NULL,
    broker_code   VARCHAR(20)   NOT NULL,
    firm_name     VARCHAR(255),

    volume        BIGINT,            -- total lots traded by this broker market-wide
    value         NUMERIC(20, 2),    -- total IDR value
    frequency     INTEGER,           -- number of trades

    created_at    TIMESTAMPTZ   NOT NULL DEFAULT NOW(),

    UNIQUE (trade_date, broker_code)
);

CREATE INDEX IF NOT EXISTS ix_market_broker_date_value
    ON market_broker_daily (trade_date, value DESC);

-- ── Per-ticker foreign-flow signals (computed) ──────────────────

CREATE TABLE IF NOT EXISTS foreign_flow_signals (
    id              SERIAL PRIMARY KEY,
    ticker          VARCHAR(10)   NOT NULL REFERENCES watchlist(ticker),
    trade_date      DATE          NOT NULL,

    nbsa            BIGINT        NOT NULL,
    z_score         NUMERIC(10, 4),           -- NULL until baseline window fills
    streak_length   INTEGER       NOT NULL DEFAULT 0,
    signal_type     VARCHAR(20),              -- foreign_accumulation | foreign_distribution | NULL

    created_at      TIMESTAMPTZ   NOT NULL DEFAULT NOW(),

    UNIQUE (ticker, trade_date)
);
