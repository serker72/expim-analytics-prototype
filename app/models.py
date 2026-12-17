from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    internal_sku: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_naive, nullable=False)

    listings: Mapped[list[MarketplaceListing]] = relationship(back_populates="product")
    receipts: Mapped[list[StockReceipt]] = relationship(back_populates="product")
    sales: Mapped[list[Sale]] = relationship(back_populates="product")


class Marketplace(Base):
    __tablename__ = "marketplaces"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)

    listings: Mapped[list[MarketplaceListing]] = relationship(back_populates="marketplace")
    sales: Mapped[list[Sale]] = relationship(back_populates="marketplace")


class MarketplaceListing(Base):
    __tablename__ = "marketplace_listings"
    __table_args__ = (UniqueConstraint("marketplace_id", "external_sku", name="uq_listing_marketplace_sku"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"), nullable=False)
    marketplace_id: Mapped[int] = mapped_column(ForeignKey("marketplaces.id", ondelete="RESTRICT"), nullable=False)
    external_sku: Mapped[str] = mapped_column(String(128), nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)

    product: Mapped[Product] = relationship(back_populates="listings")
    marketplace: Mapped[Marketplace] = relationship(back_populates="listings")


class RawMarketplaceEvent(Base):
    __tablename__ = "raw_marketplace_events"
    __table_args__ = (
        UniqueConstraint("marketplace_id", "event_type", "external_id", name="uq_raw_event_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    marketplace_id: Mapped[int] = mapped_column(ForeignKey("marketplaces.id", ondelete="RESTRICT"), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    external_id: Mapped[str] = mapped_column(String(128), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[date] = mapped_column(Date, nullable=False)
    ingested_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_naive, nullable=False)


class StockReceipt(Base):
    __tablename__ = "stock_receipts"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_receipt_qty_pos"),
        CheckConstraint("unit_cost >= 0", name="ck_receipt_cost_nonneg"),
        Index("idx_receipts_fifo", "product_id", "receipt_date", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"), nullable=False)
    receipt_date: Mapped[date] = mapped_column(Date, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    supplier: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_naive, nullable=False)

    product: Mapped[Product] = relationship(back_populates="receipts")
    allocations: Mapped[list[FifoAllocation]] = relationship(back_populates="receipt")


class Sale(Base):
    __tablename__ = "sales"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_sale_qty_pos"),
        CheckConstraint("unit_price >= 0", name="ck_sale_price_nonneg"),
        CheckConstraint("sale_type IN ('sale', 'return')", name="ck_sale_type"),
        Index("idx_sales_fifo", "product_id", "sale_date", "created_at", "id"),
        Index("idx_sales_period", "sale_date", "marketplace_id", "product_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    marketplace_id: Mapped[int] = mapped_column(ForeignKey("marketplaces.id", ondelete="RESTRICT"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"), nullable=False)
    listing_id: Mapped[int | None] = mapped_column(ForeignKey("marketplace_listings.id", ondelete="SET NULL"), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    sale_type: Mapped[str] = mapped_column(String(16), default="sale", nullable=False)
    sale_date: Mapped[date] = mapped_column(Date, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_naive, nullable=False)

    product: Mapped[Product] = relationship(back_populates="sales")
    marketplace: Mapped[Marketplace] = relationship(back_populates="sales")
    expenses: Mapped[list[FinancialExpense]] = relationship(back_populates="sale", cascade="all, delete-orphan")
    allocations: Mapped[list[FifoAllocation]] = relationship(back_populates="sale", cascade="all, delete-orphan")


class FinancialExpense(Base):
    __tablename__ = "financial_expenses"
    __table_args__ = (
        UniqueConstraint("marketplace_id", "category", "external_id", name="uq_expense_external"),
        Index("idx_expenses_sale", "sale_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    sale_id: Mapped[int | None] = mapped_column(ForeignKey("sales.id", ondelete="CASCADE"), nullable=True)
    marketplace_id: Mapped[int | None] = mapped_column(ForeignKey("marketplaces.id", ondelete="RESTRICT"), nullable=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"), nullable=True)
    expense_date: Mapped[date] = mapped_column(Date, nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)

    sale: Mapped[Sale | None] = relationship(back_populates="expenses")


class FifoAllocation(Base):
    __tablename__ = "fifo_allocations"
    __table_args__ = (
        CheckConstraint("quantity_used > 0", name="ck_alloc_qty_pos"),
        CheckConstraint("unit_cost >= 0", name="ck_alloc_unit_cost_nonneg"),
        CheckConstraint("total_cost >= 0", name="ck_alloc_total_cost_nonneg"),
        Index("idx_fifo_alloc_sale", "sale_id"),
        Index("idx_fifo_alloc_receipt", "receipt_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    sale_id: Mapped[int] = mapped_column(ForeignKey("sales.id", ondelete="CASCADE"), nullable=False)
    receipt_id: Mapped[int] = mapped_column(ForeignKey("stock_receipts.id", ondelete="RESTRICT"), nullable=False)
    quantity_used: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    total_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    sale: Mapped[Sale] = relationship(back_populates="allocations")
    receipt: Mapped[StockReceipt] = relationship(back_populates="allocations")


class OutboxEvent(Base):
    __tablename__ = "outbox_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_id: Mapped[int] = mapped_column(Integer, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_naive, nullable=False)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
