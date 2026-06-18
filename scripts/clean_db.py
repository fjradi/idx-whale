"""Drop all idx-whale tables. Run with: python scripts/clean_db.py"""

from sqlalchemy import text
from idx_whale.db.session import get_engine

TABLES = [
    "foreign_flow_signals",
    "foreign_flow_daily",
    "market_broker_daily",
    "broker_signals",
    "broker_daily",
    "ticker_daily_flow",
    "price_daily",
    "disclosure_events",
    "ingestion_runs",
    "watchlist",
]


def main() -> None:
    engine = get_engine()
    with engine.begin() as conn:
        for table in TABLES:
            conn.execute(text(f"DROP TABLE IF EXISTS {table} CASCADE"))
            print(f"  dropped {table}")
    print("Done.")


if __name__ == "__main__":
    main()
