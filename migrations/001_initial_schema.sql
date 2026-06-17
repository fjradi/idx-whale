-- IDX Whale Tracker – initial schema
-- Run once: psql $DATABASE_URL -f migrations/001_initial_schema.sql

CREATE TABLE IF NOT EXISTS watchlist (
    id          SERIAL PRIMARY KEY,
    ticker      VARCHAR(10)  NOT NULL UNIQUE,
    name        VARCHAR(255) NOT NULL,
    active      BOOLEAN      NOT NULL DEFAULT true,

    -- per-ticker overrides; NULL → use global default from watchlist.yaml
    baseline_days       INTEGER,
    min_streak          INTEGER,

    -- 'idx_central' or a full issuer disclosure URL
    disclosure_source   TEXT NOT NULL DEFAULT 'idx_central',

    created_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- ── Disclosures ───────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS disclosure_events (
    id              SERIAL PRIMARY KEY,
    ticker          VARCHAR(10)   NOT NULL REFERENCES watchlist(ticker),

    filed_at        TIMESTAMPTZ,          -- when IDX published / we first detected it
    tx_date         DATE,                 -- transaction date from the PDF

    source_url      TEXT          NOT NULL,
    content_hash    CHAR(64)      NOT NULL,  -- SHA-256 of raw PDF bytes
    pdf_path        TEXT,                    -- relative path under PDF_DIR

    entity_name     TEXT,
    role            VARCHAR(60),   -- director | commissioner | substantial_shareholder | controller
    shares_before   BIGINT,
    shares_after    BIGINT,
    pct_change      NUMERIC(10, 4),
    price_per_share NUMERIC(15, 2),
    transaction_type VARCHAR(10),  -- buy | sell

    ai_extracted    BOOLEAN       NOT NULL DEFAULT false,
    raw_text        TEXT,

    created_at      TIMESTAMPTZ   NOT NULL DEFAULT NOW(),

    UNIQUE (source_url, content_hash)
);

CREATE INDEX IF NOT EXISTS ix_disclosure_ticker_filed
    ON disclosure_events (ticker, filed_at DESC);

-- ── Broker raw data ───────────────────────────────────────────

CREATE TABLE IF NOT EXISTS broker_daily (
    id          SERIAL PRIMARY KEY,
    ticker      VARCHAR(10)     NOT NULL REFERENCES watchlist(ticker),
    trade_date  DATE            NOT NULL,
    broker_code VARCHAR(20)     NOT NULL,

    buy_volume  BIGINT          NOT NULL DEFAULT 0,
    sell_volume BIGINT          NOT NULL DEFAULT 0,
    buy_value   NUMERIC(20, 2)  NOT NULL DEFAULT 0,
    sell_value  NUMERIC(20, 2)  NOT NULL DEFAULT 0,

    created_at  TIMESTAMPTZ     NOT NULL DEFAULT NOW(),

    UNIQUE (ticker, trade_date, broker_code)
);

CREATE INDEX IF NOT EXISTS ix_broker_daily_ticker_date
    ON broker_daily (ticker, trade_date DESC);

-- ── Broker signals (computed from broker_daily) ───────────────

CREATE TABLE IF NOT EXISTS broker_signals (
    id              SERIAL PRIMARY KEY,
    ticker          VARCHAR(10)     NOT NULL REFERENCES watchlist(ticker),
    trade_date      DATE            NOT NULL,
    broker_code     VARCHAR(20)     NOT NULL,

    net_position    NUMERIC(20, 2)  NOT NULL,
    z_score         NUMERIC(10, 4),           -- NULL until baseline window fills
    streak_length   INTEGER         NOT NULL DEFAULT 0,
    signal_type     VARCHAR(20),              -- accumulation | distribution | NULL

    created_at      TIMESTAMPTZ     NOT NULL DEFAULT NOW(),

    UNIQUE (ticker, trade_date, broker_code)
);

-- ── Ticker-level daily flow aggregates ───────────────────────

CREATE TABLE IF NOT EXISTS ticker_daily_flow (
    id                  SERIAL PRIMARY KEY,
    ticker              VARCHAR(10)     NOT NULL REFERENCES watchlist(ticker),
    trade_date          DATE            NOT NULL,

    total_buy_value     NUMERIC(20, 2),
    total_sell_value    NUMERIC(20, 2),
    nbsa                NUMERIC(20, 2),       -- net buy/sell asing (foreign net)
    top5_concentration  NUMERIC(10, 4),       -- fraction of |net| from top-5 brokers

    created_at          TIMESTAMPTZ     NOT NULL DEFAULT NOW(),

    UNIQUE (ticker, trade_date)
);

-- ── Price OHLCV ───────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS price_daily (
    id          SERIAL PRIMARY KEY,
    ticker      VARCHAR(10)     NOT NULL REFERENCES watchlist(ticker),
    trade_date  DATE            NOT NULL,

    open        NUMERIC(15, 2),
    high        NUMERIC(15, 2),
    low         NUMERIC(15, 2),
    close       NUMERIC(15, 2),
    volume      BIGINT,
    source      VARCHAR(10)     NOT NULL DEFAULT 'idx',  -- idx | yfinance

    created_at  TIMESTAMPTZ     NOT NULL DEFAULT NOW(),

    UNIQUE (ticker, trade_date)
);

-- ── Ingestion audit log ───────────────────────────────────────

CREATE TABLE IF NOT EXISTS ingestion_runs (
    id                SERIAL PRIMARY KEY,
    source_type       VARCHAR(30)  NOT NULL,  -- disclosure | broker_summary | price
    ticker            VARCHAR(10),
    run_date          DATE,
    status            VARCHAR(10)  NOT NULL,  -- ok | error | partial
    records_upserted  INTEGER,
    error_message     TEXT,
    ran_at            TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
