from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ProductCreate(BaseModel):
    internal_sku: str = Field(..., min_length=1, max_length=64, examples=["SKU-C"])
    name: str = Field(..., min_length=1, max_length=255, examples=["Товар В"])
    category: str | None = Field(default="Основной ассортимент", max_length=128)

    @field_validator("internal_sku", "name")
    @classmethod
    def strip_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Поле не может быть пустым")
        return cleaned


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    internal_sku: str
    name: str
    category: str | None


class MarketplaceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str


class ReceiptCreate(BaseModel):
    product_id: int = Field(..., gt=0)
    receipt_date: date
    quantity: int = Field(..., gt=0, le=1_000_000)
    unit_cost: Decimal = Field(..., ge=0, max_digits=12, decimal_places=2)
    supplier: str | None = Field(default=None, max_length=255)


class SaleCreate(BaseModel):
    marketplace_id: int = Field(..., gt=0)
    product_id: int = Field(..., gt=0)
    sale_date: date
    quantity: int = Field(..., gt=0, le=1_000_000)
    unit_price: Decimal = Field(..., ge=0, max_digits=12, decimal_places=2)
    commission: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)
    logistics: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)
    ads: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)
    other_expense: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)


class MutationResponse(BaseModel):
    status: str = "ok"
    id: int
    message: str
    fifo_allocations_count: int
