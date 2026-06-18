from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class DisclosureEvent(Base):
    __tablename__ = "disclosure_events"
    __table_args__ = (UniqueConstraint("source_url", "content_hash"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticker: Mapped[str] = mapped_column(String(10), nullable=False)
    filed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    tx_date: Mapped[Optional[date]] = mapped_column(Date)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    pdf_path: Mapped[Optional[str]] = mapped_column(Text)
    entity_name: Mapped[Optional[str]] = mapped_column(Text)
    role: Mapped[Optional[str]] = mapped_column(String(60))
    shares_before: Mapped[Optional[int]] = mapped_column(BigInteger)
    shares_after: Mapped[Optional[int]] = mapped_column(BigInteger)
    pct_change: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 4))
    price_per_share: Mapped[Optional[Decimal]] = mapped_column(Numeric(15, 2))
    transaction_type: Mapped[Optional[str]] = mapped_column(String(10))
    ai_extracted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    raw_text: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BrokerDaily(Base):
    """DEPRECATED. Per-ticker per-broker buy/sell is not available from IDX's
    public API (only via paid Data Services). Retained for migration
    reversibility; the current ingest path writes nothing here. See
    ForeignFlowDaily for the active per-ticker flow table."""

    __tablename__ = "broker_daily"
    __table_args__ = (UniqueConstraint("ticker", "trade_date", "broker_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticker: Mapped[str] = mapped_column(String(10), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    broker_code: Mapped[str] = mapped_column(String(20), nullable=False)
    buy_volume: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    sell_volume: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    buy_value: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False, default=0)
    sell_value: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PriceDaily(Base):
    __tablename__ = "price_daily"
    __table_args__ = (UniqueConstraint("ticker", "trade_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticker: Mapped[str] = mapped_column(String(10), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    open: Mapped[Optional[Decimal]] = mapped_column(Numeric(15, 2))
    high: Mapped[Optional[Decimal]] = mapped_column(Numeric(15, 2))
    low: Mapped[Optional[Decimal]] = mapped_column(Numeric(15, 2))
    close: Mapped[Optional[Decimal]] = mapped_column(Numeric(15, 2))
    volume: Mapped[Optional[int]] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(12), nullable=False, default="idx")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ForeignFlowDaily(Base):
    """Per-ticker foreign net flow (NBSA) — the primary whale signal source.

    Populated from GetStockSummary's ForeignBuy/ForeignSell columns. NBSA =
    net buy/sell asing (foreign) = foreign_buy − foreign_sell in shares.
    """

    __tablename__ = "foreign_flow_daily"
    __table_args__ = (UniqueConstraint("ticker", "trade_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticker: Mapped[str] = mapped_column(String(10), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    foreign_buy: Mapped[Optional[int]] = mapped_column(BigInteger)
    foreign_sell: Mapped[Optional[int]] = mapped_column(BigInteger)
    nbsa: Mapped[Optional[int]] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MarketBrokerDaily(Base):
    """Market-wide per-broker daily totals — breadth / context layer.

    GetBrokerSummary returns one row per broker aggregated across the WHOLE
    market (no per-ticker split, no buy/sell split — those live behind IDX's
    paid Data Services). Stored as context, not as a per-ticker signal.
    """

    __tablename__ = "market_broker_daily"
    __table_args__ = (UniqueConstraint("trade_date", "broker_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    broker_code: Mapped[str] = mapped_column(String(20), nullable=False)
    firm_name: Mapped[Optional[str]] = mapped_column(String(255))
    volume: Mapped[Optional[int]] = mapped_column(BigInteger)
    value: Mapped[Optional[Decimal]] = mapped_column(Numeric(20, 2))
    frequency: Mapped[Optional[int]] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_type: Mapped[str] = mapped_column(String(30), nullable=False)
    ticker: Mapped[Optional[str]] = mapped_column(String(10))
    run_date: Mapped[Optional[date]] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    records_upserted: Mapped[Optional[int]] = mapped_column(Integer)
    error_message: Mapped[Optional[str]] = mapped_column(Text)
    ran_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
