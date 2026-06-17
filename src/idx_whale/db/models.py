from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Watchlist(Base):
    __tablename__ = "watchlist"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticker: Mapped[str] = mapped_column(String(10), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    baseline_days: Mapped[Optional[int]] = mapped_column(Integer)
    min_streak: Mapped[Optional[int]] = mapped_column(Integer)
    disclosure_source: Mapped[str] = mapped_column(Text, nullable=False, default="idx_central")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DisclosureEvent(Base):
    __tablename__ = "disclosure_events"
    __table_args__ = (UniqueConstraint("source_url", "content_hash"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticker: Mapped[str] = mapped_column(String(10), ForeignKey("watchlist.ticker"), nullable=False)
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
    __tablename__ = "broker_daily"
    __table_args__ = (UniqueConstraint("ticker", "trade_date", "broker_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticker: Mapped[str] = mapped_column(String(10), ForeignKey("watchlist.ticker"), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    broker_code: Mapped[str] = mapped_column(String(20), nullable=False)
    buy_volume: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    sell_volume: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    buy_value: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False, default=0)
    sell_value: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BrokerSignal(Base):
    __tablename__ = "broker_signals"
    __table_args__ = (UniqueConstraint("ticker", "trade_date", "broker_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticker: Mapped[str] = mapped_column(String(10), ForeignKey("watchlist.ticker"), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    broker_code: Mapped[str] = mapped_column(String(20), nullable=False)
    net_position: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False)
    z_score: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 4))
    streak_length: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    signal_type: Mapped[Optional[str]] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TickerDailyFlow(Base):
    __tablename__ = "ticker_daily_flow"
    __table_args__ = (UniqueConstraint("ticker", "trade_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticker: Mapped[str] = mapped_column(String(10), ForeignKey("watchlist.ticker"), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    total_buy_value: Mapped[Optional[Decimal]] = mapped_column(Numeric(20, 2))
    total_sell_value: Mapped[Optional[Decimal]] = mapped_column(Numeric(20, 2))
    nbsa: Mapped[Optional[Decimal]] = mapped_column(Numeric(20, 2))
    top5_concentration: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 4))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PriceDaily(Base):
    __tablename__ = "price_daily"
    __table_args__ = (UniqueConstraint("ticker", "trade_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticker: Mapped[str] = mapped_column(String(10), ForeignKey("watchlist.ticker"), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    open: Mapped[Optional[Decimal]] = mapped_column(Numeric(15, 2))
    high: Mapped[Optional[Decimal]] = mapped_column(Numeric(15, 2))
    low: Mapped[Optional[Decimal]] = mapped_column(Numeric(15, 2))
    close: Mapped[Optional[Decimal]] = mapped_column(Numeric(15, 2))
    volume: Mapped[Optional[int]] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(10), nullable=False, default="idx")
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
