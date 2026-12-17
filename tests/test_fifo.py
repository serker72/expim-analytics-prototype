from __future__ import annotations

from datetime import date
from decimal import Decimal
import os
import tempfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("SEED_ON_START", "false")

from app.database import Base, get_db
from app.main import app
from app.services.analytics import build_dashboard, get_sql_pnl_report
from app.services.fifo import (
    InsufficientStockError,
    ReceiptInput,
    SaleInput,
    compute_fifo_allocations,
)
from app.services.seed import seed_demo_data


@pytest.fixture()
def db_session():
    """Изолированная временная SQLite БД с включёнными внешними ключами."""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False}, future=True)

    @event.listens_for(engine, "connect")
    def _fk(dbapi_connection, _conn_record):
        cur = dbapi_connection.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.close()

    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False, future=True)
    Base.metadata.create_all(bind=engine)
    session = TestingSession()
    seed_demo_data(session)
    try:
        yield session
    finally:
        session.close()
        engine.dispose()
        if os.path.exists(path):
            os.remove(path)


@pytest.fixture()
def client(db_session):
    def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()


def test_baseline_fifo_reference_numbers(db_session):
    """Тест 1: Эталонные расчёты ТЗ по всему периоду (прибыль 1 610 ₽, остатки 2 800 ₽)."""
    dash = build_dashboard(db_session)
    k = dash["kpis"]

    assert k["revenue"] == 6900.0
    assert k["cogs"] == 4000.0
    assert k["gross_profit"] == 2900.0
    assert k["commission"] == 690.0
    assert k["logistics"] == 270.0
    assert k["ads"] == 330.0
    assert k["total_expenses"] == 1290.0
    assert k["profit"] == 1610.0
    assert k["margin_pct"] == 23.33
    assert k["stock_qty"] == 4
    assert k["stock_value"] == 2800.0
    assert k["balance_check_ok"] is True

    by_prod = {p["internal_sku"]: p for p in dash["by_product"]}
    assert by_prod["SKU-A"]["cogs"] == 2800.0
    assert by_prod["SKU-A"]["profit"] == 850.0
    assert by_prod["SKU-A"]["margin_pct"] == 18.89
    assert by_prod["SKU-A"]["stock_qty"] == 1
    assert by_prod["SKU-A"]["stock_value"] == 1000.0

    assert by_prod["SKU-B"]["cogs"] == 1200.0
    assert by_prod["SKU-B"]["profit"] == 760.0
    assert by_prod["SKU-B"]["margin_pct"] == 31.67
    assert by_prod["SKU-B"]["stock_qty"] == 3
    assert by_prod["SKU-B"]["stock_value"] == 1800.0

    by_mp = {m["marketplace_code"]: m for m in dash["by_marketplace"]}
    assert by_mp["ozon"]["profit"] == 1410.0
    assert by_mp["ozon"]["margin_pct"] == 26.11
    assert by_mp["wb"]["profit"] == 200.0
    assert by_mp["wb"]["margin_pct"] == 13.33

    # Продажа Ozon 05.12 (Товар А, 2 шт.) обязана списаться из ДВУХ партий: 800 + 1000
    ozon_a = next(s for s in dash["sales"] if s["sale_date"] == "2026-12-05")
    assert [(b["unit_cost"], b["quantity_used"]) for b in ozon_a["fifo_batches"]] == [
        (800.0, 1),
        (1000.0, 1),
    ]


def test_period_filter_preserves_chronological_fifo(db_session):
    """Тест 2: Фильтр 06.12–07.12 не должен искажать FIFO (WB списывает 1 000 ₽, а не 800 ₽)."""
    dash = build_dashboard(
        db_session,
        date_from=date(2026, 12, 6),
        date_to=date(2026, 12, 7),
    )
    k = dash["kpis"]
    assert k["revenue"] == 3900.0
    assert k["cogs"] == 2200.0
    assert k["total_expenses"] == 740.0
    assert k["profit"] == 960.0

    wb_sale = next(s for s in dash["sales"] if s["marketplace_code"] == "wb")
    assert wb_sale["cogs"] == 1000.0
    assert wb_sale["profit"] == 200.0

    # Проверка остатков на промежуточную дату 05.12 (после первой продажи, до WB и Товара Б)
    dash_dec5 = build_dashboard(db_session, date_to=date(2026, 12, 5))
    assert dash_dec5["kpis"]["stock_qty"] == 7
    assert dash_dec5["kpis"]["stock_value"] == 5000.0
    assert dash_dec5["kpis"]["balance_check_ok"] is True


def test_sql_report_has_no_fanout(db_session):
    """Тест 3: sql/report_pnl.sql не дублирует выручку и расходы при 2 партиях FIFO и 3 статьях затрат."""
    rows = get_sql_pnl_report(db_session, date_from=None, date_to=None)
    assert len(rows) == 3
    ozon_a = next(r for r in rows if r["marketplace_code"] == "ozon" and r["internal_sku"] == "SKU-A")
    assert ozon_a["qty_sold"] == 2
    assert ozon_a["revenue"] == 3000.0
    assert ozon_a["cogs"] == 1800.0
    assert ozon_a["total_expenses"] == 550.0
    assert ozon_a["profit"] == 650.0


def test_backdated_receipt_and_insufficient_stock_pure():
    """Тест 4: Чистая логика FIFO — приход задним числом меняет себестоимость и запрещает минус."""
    receipts = [
        ReceiptInput(id=1, product_id=1, receipt_date=date(2026, 12, 1), quantity=1, unit_cost=Decimal("800.00")),
        ReceiptInput(id=2, product_id=1, receipt_date=date(2026, 12, 2), quantity=1, unit_cost=Decimal("700.00")),
        ReceiptInput(id=3, product_id=1, receipt_date=date(2026, 12, 3), quantity=3, unit_cost=Decimal("1000.00")),
    ]
    sales = [
        SaleInput(id=10, product_id=1, sale_date=date(2026, 12, 5), quantity=2),
    ]
    allocs, remaining = compute_fifo_allocations(receipts, sales)
    assert [(a.receipt_id, a.quantity_used, a.total_cost) for a in allocs] == [
        (1, 1, Decimal("800.00")),
        (2, 1, Decimal("700.00")),
    ]
    assert sum(b.remaining_qty for b in remaining) == 3
    assert sum(b.remaining_value for b in remaining) == Decimal("3000.00")

    # Продажа на 02.12 не может списать партию от 03.12 (доступно только 2 шт.)
    with pytest.raises(InsufficientStockError):
        compute_fifo_allocations(
            receipts,
            [SaleInput(id=11, product_id=1, sale_date=date(2026, 12, 2), quantity=3)],
            product_label="Товар А",
        )


def test_api_mutations_and_recalculation(client):
    """Тест 5: Добавление прихода задним числом и продажи через REST API + защита от минуса (422)."""
    products = {p["internal_sku"]: p["id"] for p in client.get("/api/products").json()}
    marketplaces = {m["code"]: m["id"] for m in client.get("/api/marketplaces").json()}

    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200

    # Пытаемся продать 5 шт. Товара А при остатке 1 шт. -> ожидаем 422
    bad_resp = client.post(
        "/api/sales",
        json={
            "marketplace_id": marketplaces["ozon"],
            "product_id": products["SKU-A"],
            "sale_date": "2026-12-08",
            "quantity": 5,
            "unit_price": 1500,
        },
    )
    assert bad_resp.status_code == 422

    # Добавляем приход Товара А задним числом (02.12, 1 шт. × 700 ₽) -> FIFO пересчитывается
    rec_resp = client.post(
        "/api/receipts",
        json={
            "product_id": products["SKU-A"],
            "receipt_date": "2026-12-02",
            "quantity": 1,
            "unit_cost": 700,
            "supplier": "Срочная партия",
        },
    )
    assert rec_resp.status_code == 201

    dash = client.get("/api/dashboard").json()
    # Ozon 05.12 теперь забирает 800 + 700 = 1500, WB 06.12 забирает 1000 -> COGS по А стал 2500 (на 300 ₽ ниже)
    assert dash["kpis"]["cogs"] == 3700.0
    assert dash["kpis"]["profit"] == 1910.0
    assert dash["kpis"]["stock_qty"] == 5
    assert dash["kpis"]["balance_check_ok"] is True

    # Продаём ещё 1 шт. Товара А на 08.12 -> списывается партия от 03.12 по 1000 ₽
    sale_resp = client.post(
        "/api/sales",
        json={
            "marketplace_id": marketplaces["wb"],
            "product_id": products["SKU-A"],
            "sale_date": "2026-12-08",
            "quantity": 1,
            "unit_price": 1600,
            "commission": 160,
            "logistics": 50,
            "ads": 90,
        },
    )
    assert sale_resp.status_code == 201

    dash2 = client.get("/api/dashboard").json()
    assert dash2["kpis"]["revenue"] == 8500.0
    assert dash2["kpis"]["cogs"] == 4700.0
    assert dash2["kpis"]["stock_qty"] == 4
    assert dash2["kpis"]["balance_check_ok"] is True
