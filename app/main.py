from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import SEED_ON_START, STATIC_DIR, TEMPLATES_DIR
from app.database import SessionLocal, get_db, init_db
from app.models import (
    FinancialExpense,
    Marketplace,
    OutboxEvent,
    Product,
    Sale,
    StockReceipt,
)
from app.schemas import (
    MarketplaceOut,
    MutationResponse,
    ProductCreate,
    ProductOut,
    ReceiptCreate,
    SaleCreate,
)
from app.services.analytics import build_dashboard, get_sql_inventory_report, get_sql_pnl_report, load_sql
from app.services.fifo import InsufficientStockError, recalculate_fifo_for_product, to_money
from app.services.seed import reset_to_demo_data, seed_if_empty


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    if SEED_ON_START:
        with SessionLocal() as db:
            seed_if_empty(db)
    yield


app = FastAPI(
    title="EXPIM Управленческая аналитика (MVP)",
    description="Прототип системы товарного учёта и финансовой аналитики Ozon / Wildberries с расчётом FIFO.",
    version="1.0.0",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


@app.exception_handler(InsufficientStockError)
async def insufficient_stock_handler(_request: Request, exc: InsufficientStockError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def index(request: Request):
    return templates.TemplateResponse(request=request, name="index.html", context={})


@app.get("/health", tags=["System"])
def health() -> dict:
    return {"status": "ok"}


@app.get("/ready", tags=["System"])
def ready(db: Session = Depends(get_db)) -> dict:
    db.execute(text("SELECT 1"))
    return {"status": "ready", "database": "connected"}


@app.get("/api/dashboard", tags=["Analytics"])
def api_dashboard(
    date_from: date | None = Query(default=None, description="Начало периода продаж (YYYY-MM-DD)"),
    date_to: date | None = Query(default=None, description="Конец периода продаж и дата остатков (YYYY-MM-DD)"),
    db: Session = Depends(get_db),
) -> dict:
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="Начальная дата не может быть позже конечной даты.")
    return build_dashboard(db, date_from=date_from, date_to=date_to)


@app.get("/api/reports/sql", tags=["Analytics"])
def api_sql_report(
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict:
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="Начальная дата не может быть позже конечной даты.")
    return {
        "sql_pnl": load_sql("report_pnl.sql"),
        "rows": get_sql_pnl_report(db, date_from, date_to),
        "sql_inventory": load_sql("report_inventory.sql"),
        "inventory_rows": get_sql_inventory_report(db, date_to),
    }


@app.get("/api/products", response_model=list[ProductOut], tags=["Catalog"])
def list_products(db: Session = Depends(get_db)) -> list[Product]:
    return list(db.scalars(select(Product).order_by(Product.internal_sku)).all())


@app.post("/api/products", response_model=ProductOut, status_code=201, tags=["Catalog"])
def create_product(payload: ProductCreate, db: Session = Depends(get_db)) -> Product:
    product = Product(
        internal_sku=payload.internal_sku,
        name=payload.name,
        category=payload.category,
    )
    db.add(product)
    try:
        db.commit()
        db.refresh(product)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"Товар с артикулом {payload.internal_sku} уже существует.")
    return product


@app.get("/api/marketplaces", response_model=list[MarketplaceOut], tags=["Catalog"])
def list_marketplaces(db: Session = Depends(get_db)) -> list[Marketplace]:
    return list(db.scalars(select(Marketplace).order_by(Marketplace.id)).all())


@app.get("/api/receipts", tags=["Operations"])
def list_receipts(
    as_of_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[dict]:
    return get_sql_inventory_report(db, as_of_date)


@app.post("/api/receipts", response_model=MutationResponse, status_code=201, tags=["Operations"])
def create_receipt(payload: ReceiptCreate, db: Session = Depends(get_db)) -> MutationResponse:
    product = db.get(Product, payload.product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Указанный товар не найден.")

    try:
        receipt = StockReceipt(
            product_id=payload.product_id,
            receipt_date=payload.receipt_date,
            quantity=payload.quantity,
            unit_cost=to_money(payload.unit_cost),
            supplier=(payload.supplier or "").strip() or None,
        )
        db.add(receipt)
        db.flush()

        db.add(
            OutboxEvent(
                event_type="receipt.created",
                aggregate_id=receipt.id,
                payload_json=json.dumps(
                    {
                        "receipt_id": receipt.id,
                        "product_id": receipt.product_id,
                        "receipt_date": receipt.receipt_date.isoformat(),
                        "quantity": receipt.quantity,
                        "unit_cost": str(receipt.unit_cost),
                    },
                    ensure_ascii=False,
                ),
            )
        )

        # Полный детерминированный пересчёт FIFO для SKU (корректно обрабатывает ввод задним числом)
        alloc_count = recalculate_fifo_for_product(db, receipt.product_id, emit_outbox=True)
        db.commit()
    except InsufficientStockError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

    return MutationResponse(
        id=receipt.id,
        message=f"Поступление добавлено ({product.name}: {receipt.quantity} шт. × {receipt.unit_cost:.2f} ₽). FIFO пересчитан.",
        fifo_allocations_count=alloc_count,
    )


@app.get("/api/sales", tags=["Operations"])
def list_sales(
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[dict]:
    from app.services.analytics import get_sales_details

    return get_sales_details(db, date_from, date_to)


@app.post("/api/sales", response_model=MutationResponse, status_code=201, tags=["Operations"])
def create_sale(payload: SaleCreate, db: Session = Depends(get_db)) -> MutationResponse:
    product = db.get(Product, payload.product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Указанный товар не найден.")

    marketplace = db.get(Marketplace, payload.marketplace_id)
    if not marketplace:
        raise HTTPException(status_code=404, detail="Указанный маркетплейс не найден.")

    try:
        sale = Sale(
            marketplace_id=payload.marketplace_id,
            product_id=payload.product_id,
            sale_type="sale",
            sale_date=payload.sale_date,
            quantity=payload.quantity,
            unit_price=to_money(payload.unit_price),
        )
        db.add(sale)
        db.flush()

        expense_items = [
            ("commission", to_money(payload.commission)),
            ("logistics", to_money(payload.logistics)),
            ("ads", to_money(payload.ads)),
            ("other", to_money(payload.other_expense)),
        ]
        for category, amount in expense_items:
            if amount > Decimal("0.00"):
                db.add(
                    FinancialExpense(
                        sale_id=sale.id,
                        marketplace_id=sale.marketplace_id,
                        product_id=sale.product_id,
                        expense_date=sale.sale_date,
                        category=category,
                        amount=amount,
                        external_id=f"MAN-SALE-{sale.id}-{category.upper()}",
                    )
                )

        db.add(
            OutboxEvent(
                event_type="sale.recorded",
                aggregate_id=sale.id,
                payload_json=json.dumps(
                    {
                        "sale_id": sale.id,
                        "marketplace": marketplace.code,
                        "product_id": sale.product_id,
                        "sale_date": sale.sale_date.isoformat(),
                        "quantity": sale.quantity,
                        "unit_price": str(sale.unit_price),
                    },
                    ensure_ascii=False,
                ),
            )
        )

        # Проверяем достаточность остатков на дату продажи и пересчитываем FIFO атомарно
        alloc_count = recalculate_fifo_for_product(db, sale.product_id, emit_outbox=True)
        db.commit()
    except InsufficientStockError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

    return MutationResponse(
        id=sale.id,
        message=f"Продажа добавлена ({marketplace.name}, {product.name}: {sale.quantity} шт.). FIFO пересчитан.",
        fifo_allocations_count=alloc_count,
    )


@app.post("/api/demo/reset", tags=["System"])
def reset_demo(db: Session = Depends(get_db)) -> dict:
    reset_to_demo_data(db)
    return {"status": "ok", "message": "База сброшена к эталонным тестовым данным EXPIM."}
