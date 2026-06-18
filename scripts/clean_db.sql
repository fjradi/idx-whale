-- Drop all idx-whale tables in dependency order.
-- Run with: psql $DATABASE_URL -f scripts/clean_db.sql

DROP TABLE IF EXISTS foreign_flow_signals CASCADE;
DROP TABLE IF EXISTS foreign_flow_daily CASCADE;
DROP TABLE IF EXISTS market_broker_daily CASCADE;
DROP TABLE IF EXISTS broker_signals CASCADE;
DROP TABLE IF EXISTS broker_daily CASCADE;
DROP TABLE IF EXISTS ticker_daily_flow CASCADE;
DROP TABLE IF EXISTS price_daily CASCADE;
DROP TABLE IF EXISTS disclosure_events CASCADE;
DROP TABLE IF EXISTS ingestion_runs CASCADE;
DROP TABLE IF EXISTS watchlist CASCADE;
