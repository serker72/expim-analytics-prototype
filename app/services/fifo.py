from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import FifoAllocation, OutboxEvent, Product, Sale, StockReceipt

TWO_PLACES = Decimal("0.01")


def to_money(value: Decimal | int | float | str | None) -> Decimal:
    """Безопасное приведение денежного значения к Decimal(0.01) с ROUND_HALF_UP."""
    if value is None:
        return Decimal("0.00")
    return Decimal(str(value)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class ReceiptInput:
    id: int
    product_id: int
    receipt_date: date
    quantity: int
    unit_cost: Decimal
    created_at: datetime | None = None


@dataclass(frozen=True)
class SaleInput:
    id: int
    product_id: int
    sale_date: date
    quantity: int
    created_at: datetime | None = None


@dataclass(frozen=True)
class AllocationResult:
    sale_id: int
    receipt_id: int
    quantity_used: int
    unit_cost: Decimal
    total_cost: Decimal


@dataclass(frozen=True)
class RemainingBatch:
    receipt_id: int
    receipt_date: date
    remaining_qty: int
    unit_cost: Decimal
    remaining_value: Decimal


class InsufficientStockError(ValueError):
    """Возникает при попытке списать больше товара, чем поступило на дату продажи."""

    def __init__(
        self,
        *,
        product_id: int,
        sale_id: int,
        sale_date: date,
        required_qty: int,
        available_qty: int,
        product_label: str | None = None,
    ) -> None:
        self.product_id = product_id
        self.sale_id = sale_id
        self.sale_date = sale_date
        self.required_qty = required_qty
        self.available_qty = available_qty
        label = product_label or f"SKU #{product_id}"
        super().__init__(
            f"Недостаточно остатка для «{label}» на {sale_date.strftime('%d.%m.%Y')}: "
            f"требуется {required_qty} шт., доступно из партий до этой даты — {available_qty} шт."
        )


def compute_fifo_allocations(
    receipts: list[ReceiptInput],
    sales: list[SaleInput],
    *,
    product_label: str | None = None,
) -> tuple[list[AllocationResult], list[RemainingBatch]]:
    """Чистая функция детерминированного расчёта FIFO по одному товару.

    Гарантии:
    - Списание идёт строго по хронологии (receipt_date, created_at, id).
    - Продажа может списывать ТОЛЬКО партии, поступившие не позднее sale_date
      (receipt_date <= sale_date).
    - Арифметика выполняется в Decimal с округлением ROUND_HALF_UP.
    - При нехватке остатка возбуждается InsufficientStockError.
    """
    ordered_receipts = sorted(
        receipts,
        key=lambda r: (r.receipt_date, r.created_at or datetime.min, r.id),
    )
    ordered_sales = sorted(
        sales,
        key=lambda s: (s.sale_date, s.created_at or datetime.min, s.id),
    )

    # Мутабельное состояние остатков в рамках одного детерминированного прогона
    pools: list[dict] = [
        {
            "receipt": r,
            "remaining": int(r.quantity),
            "unit_cost": to_money(r.unit_cost),
        }
        for r in ordered_receipts
    ]

    allocations: list[AllocationResult] = []

    for sale in ordered_sales:
        needed = int(sale.quantity)
        available = sum(p["remaining"] for p in pools if p["receipt"].receipt_date <= sale.sale_date)
        if available < needed:
            raise InsufficientStockError(
                product_id=sale.product_id,
                sale_id=sale.id,
                sale_date=sale.sale_date,
                required_qty=needed,
                available_qty=available,
                product_label=product_label,
            )

        for pool in pools:
            if needed == 0:
                break
            if pool["remaining"] <= 0:
                continue
            if pool["receipt"].receipt_date > sale.sale_date:
                # Из-за сортировки по дате последующие партии тоже новее даты продажи
                break

            take = min(pool["remaining"], needed)
            unit_cost = pool["unit_cost"]
            total_cost = to_money(unit_cost * take)
            allocations.append(
                AllocationResult(
                    sale_id=sale.id,
                    receipt_id=pool["receipt"].id,
                    quantity_used=take,
                    unit_cost=unit_cost,
                    total_cost=total_cost,
                )
            )
            pool["remaining"] -= take
            needed -= take

    remaining_batches = [
        RemainingBatch(
            receipt_id=p["receipt"].id,
            receipt_date=p["receipt"].receipt_date,
            remaining_qty=p["remaining"],
            unit_cost=p["unit_cost"],
            remaining_value=to_money(p["unit_cost"] * p["remaining"]),
        )
        for p in pools
        if p["remaining"] > 0
    ]
    return allocations, remaining_batches


def recalculate_fifo_for_product(db: Session, product_id: int, *, emit_outbox: bool = True) -> int:
    """Пересчитывает проекцию fifo_allocations для одного товара в текущей транзакции."""
    product = db.get(Product, product_id)
    product_label = product.name if product else f"SKU #{product_id}"

    db_receipts = db.scalars(
        select(StockReceipt)
        .where(StockReceipt.product_id == product_id)
        .order_by(StockReceipt.receipt_date, StockReceipt.created_at, StockReceipt.id)
    ).all()

    db_sales = db.scalars(
        select(Sale)
        .where(
            Sale.product_id == product_id,
            Sale.is_active.is_(True),
            Sale.sale_type == "sale",
        )
        .order_by(Sale.sale_date, Sale.created_at, Sale.id)
    ).all()

    receipt_inputs = [
        ReceiptInput(
            id=r.id,
            product_id=r.product_id,
            receipt_date=r.receipt_date,
            quantity=r.quantity,
            unit_cost=to_money(r.unit_cost),
            created_at=r.created_at,
        )
        for r in db_receipts
    ]
    sale_inputs = [
        SaleInput(
            id=s.id,
            product_id=s.product_id,
            sale_date=s.sale_date,
            quantity=s.quantity,
            created_at=s.created_at,
        )
        for s in db_sales
    ]

    allocations, remaining_batches = compute_fifo_allocations(
        receipt_inputs,
        sale_inputs,
        product_label=product_label,
    )

    sale_ids = [s.id for s in db_sales]
    if sale_ids:
        db.execute(delete(FifoAllocation).where(FifoAllocation.sale_id.in_(sale_ids)))

    for alloc in allocations:
        db.add(
            FifoAllocation(
                sale_id=alloc.sale_id,
                receipt_id=alloc.receipt_id,
                quantity_used=alloc.quantity_used,
                unit_cost=alloc.unit_cost,
                total_cost=alloc.total_cost,
            )
        )

    if emit_outbox:
        remaining_qty = sum(b.remaining_qty for b in remaining_batches)
        remaining_val = str(sum((b.remaining_value for b in remaining_batches), Decimal("0.00")))
        db.add(
            OutboxEvent(
                event_type="fifo.recalculated",
                aggregate_id=product_id,
                payload_json=json.dumps(
                    {
                        "product_id": product_id,
                        "product_name": product_label,
                        "allocations_count": len(allocations),
                        "remaining_qty": remaining_qty,
                        "remaining_value": remaining_val,
                    },
                    ensure_ascii=False,
                ),
            )
        )

    db.flush()
    return len(allocations)


def recalculate_all_products(db: Session, *, emit_outbox: bool = False) -> int:
    product_ids = db.scalars(select(Product.id).order_by(Product.id)).all()
    total = 0
    for pid in product_ids:
        total += recalculate_fifo_for_product(db, pid, emit_outbox=emit_outbox)
    return total
