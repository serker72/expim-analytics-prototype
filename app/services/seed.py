from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import (
    FifoAllocation,
    FinancialExpense,
    Marketplace,
    MarketplaceListing,
    OutboxEvent,
    Product,
    RawMarketplaceEvent,
    Sale,
    StockReceipt,
)
from app.services.fifo import recalculate_all_products


def seed_demo_data(db: Session) -> None:
    """Загружает эталонные тестовые данные из ТЗ EXPIM (декабрь 2026)."""
    ozon = Marketplace(code="ozon", name="Ozon")
    wb = Marketplace(code="wb", name="Wildberries")
    db.add_all([ozon, wb])
    db.flush()

    prod_a = Product(internal_sku="SKU-A", name="Товар А", category="Основная категория")
    prod_b = Product(internal_sku="SKU-B", name="Товар Б", category="Основная категория")
    db.add_all([prod_a, prod_b])
    db.flush()

    # Пример маппинга разных внешних идентификаторов на один внутренний товар
    db.add_all(
        [
            MarketplaceListing(product_id=prod_a.id, marketplace_id=ozon.id, external_sku="OZN-A-1001", external_id="1001"),
            MarketplaceListing(product_id=prod_a.id, marketplace_id=wb.id, external_sku="WB-90451201", external_id="90451201"),
            MarketplaceListing(product_id=prod_b.id, marketplace_id=ozon.id, external_sku="OZN-B-2002", external_id="2002"),
            MarketplaceListing(product_id=prod_b.id, marketplace_id=wb.id, external_sku="WB-90452202", external_id="90452202"),
        ]
    )

    # Поступления товаров из ТЗ
    receipts = [
        StockReceipt(
            product_id=prod_a.id,
            receipt_date=date(2026, 12, 1),
            quantity=1,
            unit_cost=Decimal("800.00"),
            supplier="Поставщик №1 (партия 1)",
            created_at=datetime(2026, 12, 1, 9, 0, 0),
        ),
        StockReceipt(
            product_id=prod_a.id,
            receipt_date=date(2026, 12, 3),
            quantity=3,
            unit_cost=Decimal("1000.00"),
            supplier="Поставщик №1 (партия 2)",
            created_at=datetime(2026, 12, 3, 9, 0, 0),
        ),
        StockReceipt(
            product_id=prod_b.id,
            receipt_date=date(2026, 12, 4),
            quantity=5,
            unit_cost=Decimal("600.00"),
            supplier="Поставщик №2",
            created_at=datetime(2026, 12, 4, 9, 0, 0),
        ),
    ]
    db.add_all(receipts)
    db.flush()

    # Продажи и прямые расходы из ТЗ
    sale_1 = Sale(
        marketplace_id=ozon.id,
        product_id=prod_a.id,
        external_id="OZN-DEMO-0001",
        sale_type="sale",
        sale_date=date(2026, 12, 5),
        quantity=2,
        unit_price=Decimal("1500.00"),
        created_at=datetime(2026, 12, 5, 10, 0, 0),
    )
    sale_2 = Sale(
        marketplace_id=wb.id,
        product_id=prod_a.id,
        external_id="WB-DEMO-0002",
        sale_type="sale",
        sale_date=date(2026, 12, 6),
        quantity=1,
        unit_price=Decimal("1500.00"),
        created_at=datetime(2026, 12, 6, 10, 0, 0),
    )
    sale_3 = Sale(
        marketplace_id=ozon.id,
        product_id=prod_b.id,
        external_id="OZN-DEMO-0003",
        sale_type="sale",
        sale_date=date(2026, 12, 7),
        quantity=2,
        unit_price=Decimal("1200.00"),
        created_at=datetime(2026, 12, 7, 10, 0, 0),
    )
    db.add_all([sale_1, sale_2, sale_3])
    db.flush()

    expenses = [
        # Ozon — Товар А
        FinancialExpense(sale_id=sale_1.id, marketplace_id=ozon.id, product_id=prod_a.id, expense_date=sale_1.sale_date, category="commission", amount=Decimal("300.00"), external_id="EXP-OZN-1-COM"),
        FinancialExpense(sale_id=sale_1.id, marketplace_id=ozon.id, product_id=prod_a.id, expense_date=sale_1.sale_date, category="logistics", amount=Decimal("100.00"), external_id="EXP-OZN-1-LOG"),
        FinancialExpense(sale_id=sale_1.id, marketplace_id=ozon.id, product_id=prod_a.id, expense_date=sale_1.sale_date, category="ads", amount=Decimal("150.00"), external_id="EXP-OZN-1-ADS"),
        # WB — Товар А
        FinancialExpense(sale_id=sale_2.id, marketplace_id=wb.id, product_id=prod_a.id, expense_date=sale_2.sale_date, category="commission", amount=Decimal("150.00"), external_id="EXP-WB-2-COM"),
        FinancialExpense(sale_id=sale_2.id, marketplace_id=wb.id, product_id=prod_a.id, expense_date=sale_2.sale_date, category="logistics", amount=Decimal("50.00"), external_id="EXP-WB-2-LOG"),
        FinancialExpense(sale_id=sale_2.id, marketplace_id=wb.id, product_id=prod_a.id, expense_date=sale_2.sale_date, category="ads", amount=Decimal("100.00"), external_id="EXP-WB-2-ADS"),
        # Ozon — Товар Б
        FinancialExpense(sale_id=sale_3.id, marketplace_id=ozon.id, product_id=prod_b.id, expense_date=sale_3.sale_date, category="commission", amount=Decimal("240.00"), external_id="EXP-OZN-3-COM"),
        FinancialExpense(sale_id=sale_3.id, marketplace_id=ozon.id, product_id=prod_b.id, expense_date=sale_3.sale_date, category="logistics", amount=Decimal("120.00"), external_id="EXP-OZN-3-LOG"),
        FinancialExpense(sale_id=sale_3.id, marketplace_id=ozon.id, product_id=prod_b.id, expense_date=sale_3.sale_date, category="ads", amount=Decimal("80.00"), external_id="EXP-OZN-3-ADS"),
    ]
    db.add_all(expenses)
    db.flush()

    recalculate_all_products(db, emit_outbox=True)

    db.add(
        OutboxEvent(
            event_type="demo.seeded",
            aggregate_id=0,
            payload_json=json.dumps(
                {"receipts": 3, "sales": 3, "expenses": 9, "period": "2026-12-01..2026-12-07"},
                ensure_ascii=False,
            ),
        )
    )
    db.commit()


def seed_if_empty(db: Session) -> bool:
    count = db.scalar(select(func.count(Product.id))) or 0
    if count == 0:
        seed_demo_data(db)
        return True
    return False


def reset_to_demo_data(db: Session) -> None:
    """Полный сброс БД к эталонному набору данных из ТЗ."""
    db.execute(delete(OutboxEvent))
    db.execute(delete(FifoAllocation))
    db.execute(delete(FinancialExpense))
    db.execute(delete(Sale))
    db.execute(delete(StockReceipt))
    db.execute(delete(RawMarketplaceEvent))
    db.execute(delete(MarketplaceListing))
    db.execute(delete(Product))
    db.execute(delete(Marketplace))
    db.commit()
    seed_demo_data(db)
