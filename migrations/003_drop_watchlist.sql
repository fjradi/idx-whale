-- Migration 003: drop watchlist table
-- All tickers are now tracked dynamically from IDX; no static watchlist needed.

-- Drop FK constraints referencing watchlist.ticker
ALTER TABLE disclosure_events DROP CONSTRAINT IF EXISTS disclosure_events_ticker_fkey;
ALTER TABLE broker_daily      DROP CONSTRAINT IF EXISTS broker_daily_ticker_fkey;
ALTER TABLE price_daily       DROP CONSTRAINT IF EXISTS price_daily_ticker_fkey;
ALTER TABLE foreign_flow_daily DROP CONSTRAINT IF EXISTS foreign_flow_daily_ticker_fkey;

DROP TABLE IF EXISTS watchlist;
