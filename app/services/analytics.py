from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from functools import lru_cache

from sqlalchemy import select, text
from sqlalchemy.orm import Session, joinedload

from app.config import SQL_DIR
from app.models import FifoAllocation, OutboxEvent, Product, Sale, StockReceipt
from app.services.fifo import to_money


@lru_cache(maxsize=8)
def load_sql(filename: str) -> str:
    lines = (SQL_DIR / filename).read_text(encoding="utf-8").splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith("--"))


def _pct(part: Decimal, whole: Decimal) -> float:
    if whole <= 0:
        return 0.0
    return float(to_money(part * Decimal("100") / whole))


def _f(val: Decimal) -> float:
    return float(to_money(val))


def get_sql_pnl_report(db: Session, date_from: date | None, date_to: date | None) -> list[dict]:
    sql_text = load_sql("report_pnl.sql")
    params = {
        "date_from": date_from.isoformat() if date_from else None,
        "date_to": date_to.isoformat() if date_to else None,
    }
    rows = db.execute(text(sql_text), params).mappings().all()
    result = []
    for r in rows:
        result.append(
            {
                "marketplace_code": r["marketplace_code"],
                "marketplace_name": r["marketplace_name"],
                "product_id": int(r["product_id"]),
                "internal_sku": r["internal_sku"],
                "product_name": r["product_name"],
                "operations_count": int(r["operations_count"]),
                "qty_sold": int(r["qty_sold"]),
                "revenue": _f(to_money(r["revenue"])),
                "cogs": _f(to_money(r["cogs"])),
                "commission": _f(to_money(r["commission"])),
                "logistics": _f(to_money(r["logistics"])),
                "ads": _f(to_money(r["ads"])),
                "other_expense": _f(to_money(r["other_expense"])),
                "total_expenses": _f(to_money(r["total_expenses"])),
                "profit": _f(to_money(r["profit"])),
                "margin_pct": _f(to_money(r["margin_pct"])),
            }
        )
    return result


def get_sql_inventory_report(db: Session, as_of_date: date | None) -> list[dict]:
    sql_text = load_sql("report_inventory.sql")
    params = {"as_of_date": as_of_date.isoformat() if as_of_date else None}
    rows = db.execute(text(sql_text), params).mappings().all()
    result = []
    for r in rows:
        received = int(r["received_qty"])
        consumed = int(r["consumed_qty"])
        remaining = int(r["remaining_qty"])
        if remaining == 0:
            status = "exhausted"
            status_label = "Израсходована"
        elif consumed == 0:
            status = "full"
            status_label = "В наличии"
        else:
            status = "partial"
            status_label = "Частично списана"
        result.append(
            {
                "receipt_id": int(r["receipt_id"]),
                "receipt_date": str(r["receipt_date"]),
                "product_id": int(r["product_id"]),
                "internal_sku": r["internal_sku"],
                "product_name": r["product_name"],
                "supplier": r["supplier"],
                "received_qty": received,
                "consumed_qty": consumed,
                "remaining_qty": remaining,
                "unit_cost": _f(to_money(r["unit_cost"])),
                "total_cost": _f(to_money(r["total_cost"])),
                "remaining_value": _f(to_money(r["remaining_value"])),
                "status": status,
                "status_label": status_label,
            }
        )
    return result


def get_sales_details(db: Session, date_from: date | None, date_to: date | None) -> list[dict]:
    stmt = (
        select(Sale)
        .options(
            joinedload(Sale.product),
            joinedload(Sale.marketplace),
            joinedload(Sale.expenses),
            joinedload(Sale.allocations).joinedload(FifoAllocation.receipt),
        )
        .where(Sale.is_active.is_(True), Sale.sale_type == "sale")
        .order_by(Sale.sale_date, Sale.created_at, Sale.id)
    )
    if date_from is not None:
        stmt = stmt.where(Sale.sale_date >= date_from)
    if date_to is not None:
        stmt = stmt.where(Sale.sale_date <= date_to)

    sales = db.scalars(stmt).unique().all()
    details: list[dict] = []

    for sale in sales:
        revenue = to_money(to_money(sale.unit_price) * sale.quantity)
        sorted_allocs = sorted(
            sale.allocations,
            key=lambda a: (a.receipt.receipt_date, a.receipt.created_at, a.receipt_id),
        )
        alloc_items = [
            {
                "receipt_id": a.receipt_id,
                "receipt_date": a.receipt.receipt_date.isoformat(),
                "supplier": a.receipt.supplier or "—",
                "quantity_used": a.quantity_used,
                "unit_cost": _f(to_money(a.unit_cost)),
                "total_cost": _f(to_money(a.total_cost)),
            }
            for a in sorted_allocs
        ]
        cogs = sum((to_money(a.total_cost) for a in sorted_allocs), Decimal("0.00"))
        avg_unit_cost = to_money(cogs / sale.quantity) if sale.quantity > 0 else Decimal("0.00")

        exp_map: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
        for exp in sale.expenses:
            exp_map[exp.category] += to_money(exp.amount)

        commission = exp_map["commission"]
        logistics = exp_map["logistics"]
        ads = exp_map["ads"]
        other_expense = sum(
            (amt for cat, amt in exp_map.items() if cat not in {"commission", "logistics", "ads"}),
            Decimal("0.00"),
        )
        total_expenses = commission + logistics + ads + other_expense
        profit = revenue - cogs - total_expenses

        details.append(
            {
                "sale_id": sale.id,
                "external_id": sale.external_id or f"MAN-{sale.id:04d}",
                "sale_date": sale.sale_date.isoformat(),
                "marketplace_id": sale.marketplace_id,
                "marketplace_code": sale.marketplace.code,
                "marketplace_name": sale.marketplace.name,
                "product_id": sale.product_id,
                "internal_sku": sale.product.internal_sku,
                "product_name": sale.product.name,
                "quantity": sale.quantity,
                "unit_price": _f(to_money(sale.unit_price)),
                "avg_unit_cost": _f(avg_unit_cost),
                "revenue": _f(revenue),
                "cogs": _f(cogs),
                "gross_profit": _f(revenue - cogs),
                "commission": _f(commission),
                "logistics": _f(logistics),
                "ads": _f(ads),
                "other_expense": _f(other_expense),
                "total_expenses": _f(total_expenses),
                "profit": _f(profit),
                "margin_pct": _pct(profit, revenue),
                "fifo_batches": alloc_items,
            }
        )
    return details


def _build_insights(
    kpis: dict,
    by_product: list[dict],
    by_marketplace: list[dict],
    sales_details: list[dict],
) -> list[dict]:
    insights: list[dict] = []
    if not sales_details:
        insights.append(
            {
                "level": "info",
                "title": "За выбранный период продаж нет",
                "text": "KPI продаж обнулены, но остатки товаров показаны на конечную дату фильтра.",
            }
        )
        return insights

    # 1. Самый прибыльный товар
    top_prod = max([p for p in by_product if p["qty_sold"] > 0], key=lambda p: p["profit"], default=None)
    if top_prod:
        insights.append(
            {
                "level": "positive",
                "title": f"Лидер по прибыли — {top_prod['product_name']}",
                "text": (
                    f"Принёс {top_prod['profit']:.2f} ₽ при маржинальности {top_prod['margin_pct']:.2f}%. "
                    f"В остатках сейчас {top_prod['stock_qty']} шт. на {top_prod['stock_value']:.2f} ₽."
                ),
            }
        )

    # 2. Главная статья расходов
    total_exp = Decimal(str(kpis["total_expenses"]))
    if total_exp > 0:
        categories = [
            ("Комиссия МП", Decimal(str(kpis["commission"]))),
            ("Реклама", Decimal(str(kpis["ads"]))),
            ("Логистика", Decimal(str(kpis["logistics"]))),
            ("Прочие расходы", Decimal(str(kpis["other_expense"]))),
        ]
        top_cat, top_val = max(categories, key=lambda x: x[1])
        insights.append(
            {
                "level": "warning",
                "title": f"Крупнейшая статья расходов — {top_cat}",
                "text": f"{top_val:.2f} ₽ ({_pct(top_val, total_exp):.1f}% всех расходов за период).",
            }
        )

    # 3. Сравнение одного и того же товара на разных площадках (инсайт про FIFO и рекламу)
    by_prod_mp: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in sales_details:
        by_prod_mp[(row["product_name"], row["marketplace_name"])].append(row)

    product_names = {k[0] for k in by_prod_mp}
    for pname in sorted(product_names):
        mps = sorted({k[1] for k in by_prod_mp if k[0] == pname})
        if len(mps) >= 2:
            stats = []
            for mp in mps:
                rows = by_prod_mp[(pname, mp)]
                rev = sum(Decimal(str(r["revenue"])) for r in rows)
                cogs = sum(Decimal(str(r["cogs"])) for r in rows)
                ads = sum(Decimal(str(r["ads"])) for r in rows)
                prof = sum(Decimal(str(r["profit"])) for r in rows)
                qty = sum(r["quantity"] for r in rows)
                stats.append(
                    {
                        "mp": mp,
                        "margin": _pct(prof, rev),
                        "avg_cogs": to_money(cogs / qty) if qty else Decimal("0.00"),
                        "ads_per_unit": to_money(ads / qty) if qty else Decimal("0.00"),
                    }
                )
            best = max(stats, key=lambda s: s["margin"])
            worst = min(stats, key=lambda s: s["margin"])
            if best["mp"] != worst["mp"] and abs(best["margin"] - worst["margin"]) >= 1.0:
                insights.append(
                    {
                        "level": "info",
                        "title": f"Разница маржи по «{pname}»: {best['mp']} vs {worst['mp']}",
                        "text": (
                            f"{best['mp']}: {best['margin']:.2f}% (ср. FIFO {best['avg_cogs']:.0f} ₽/шт., "
                            f"реклама {best['ads_per_unit']:.0f} ₽/шт.) против "
                            f"{worst['mp']}: {worst['margin']:.2f}% (ср. FIFO {worst['avg_cogs']:.0f} ₽/шт., "
                            f"реклама {worst['ads_per_unit']:.0f} ₽/шт.)."
                        ),
                    }
                )
                break

    return insights


def build_dashboard(db: Session, date_from: date | None = None, date_to: date | None = None) -> dict:
    # 1. Полный отчёт через SQL (без fan-out)
    matrix_rows = get_sql_pnl_report(db, date_from, date_to)
    inventory_batches = get_sql_inventory_report(db, date_to)
    sales_details = get_sales_details(db, date_from, date_to)

    # 2. Базовый каталог товаров для остатков (даже если продаж в периоде не было)
    products = db.scalars(select(Product).order_by(Product.internal_sku)).all()
    stock_by_product: dict[int, dict] = defaultdict(lambda: {"qty": 0, "value": Decimal("0.00"), "purchased_value": Decimal("0.00")})
    for b in inventory_batches:
        st = stock_by_product[b["product_id"]]
        st["qty"] += b["remaining_qty"]
        st["value"] += to_money(b["remaining_value"])
        st["purchased_value"] += to_money(b["total_cost"])

    # 3. Агрегация по товарам
    prod_agg: dict[int, dict] = {}
    for p in products:
        prod_agg[p.id] = {
            "product_id": p.id,
            "internal_sku": p.internal_sku,
            "product_name": p.name,
            "operations_count": 0,
            "qty_sold": 0,
            "revenue": Decimal("0.00"),
            "cogs": Decimal("0.00"),
            "commission": Decimal("0.00"),
            "logistics": Decimal("0.00"),
            "ads": Decimal("0.00"),
            "other_expense": Decimal("0.00"),
            "total_expenses": Decimal("0.00"),
            "profit": Decimal("0.00"),
        }

    mp_agg: dict[str, dict] = {}

    for row in matrix_rows:
        pa = prod_agg[row["product_id"]]
        pa["operations_count"] += row["operations_count"]
        pa["qty_sold"] += row["qty_sold"]
        pa["revenue"] += to_money(row["revenue"])
        pa["cogs"] += to_money(row["cogs"])
        pa["commission"] += to_money(row["commission"])
        pa["logistics"] += to_money(row["logistics"])
        pa["ads"] += to_money(row["ads"])
        pa["other_expense"] += to_money(row["other_expense"])
        pa["total_expenses"] += to_money(row["total_expenses"])
        pa["profit"] += to_money(row["profit"])

        code = row["marketplace_code"]
        if code not in mp_agg:
            mp_agg[code] = {
                "marketplace_code": code,
                "marketplace_name": row["marketplace_name"],
                "operations_count": 0,
                "qty_sold": 0,
                "revenue": Decimal("0.00"),
                "cogs": Decimal("0.00"),
                "commission": Decimal("0.00"),
                "logistics": Decimal("0.00"),
                "ads": Decimal("0.00"),
                "other_expense": Decimal("0.00"),
                "total_expenses": Decimal("0.00"),
                "profit": Decimal("0.00"),
            }
        ma = mp_agg[code]
        ma["operations_count"] += row["operations_count"]
        ma["qty_sold"] += row["qty_sold"]
        ma["revenue"] += to_money(row["revenue"])
        ma["cogs"] += to_money(row["cogs"])
        ma["commission"] += to_money(row["commission"])
        ma["logistics"] += to_money(row["logistics"])
        ma["ads"] += to_money(row["ads"])
        ma["other_expense"] += to_money(row["other_expense"])
        ma["total_expenses"] += to_money(row["total_expenses"])
        ma["profit"] += to_money(row["profit"])

    by_product = []
    for p in products:
        pa = prod_agg[p.id]
        st = stock_by_product[p.id]
        by_product.append(
            {
                "product_id": p.id,
                "internal_sku": p.internal_sku,
                "product_name": p.name,
                "operations_count": pa["operations_count"],
                "qty_sold": pa["qty_sold"],
                "revenue": _f(pa["revenue"]),
                "cogs": _f(pa["cogs"]),
                "commission": _f(pa["commission"]),
                "logistics": _f(pa["logistics"]),
                "ads": _f(pa["ads"]),
                "other_expense": _f(pa["other_expense"]),
                "total_expenses": _f(pa["total_expenses"]),
                "profit": _f(pa["profit"]),
                "margin_pct": _pct(pa["profit"], pa["revenue"]),
                "stock_qty": st["qty"],
                "stock_value": _f(st["value"]),
            }
        )

    by_marketplace = []
    for code in sorted(mp_agg):
        ma = mp_agg[code]
        by_marketplace.append(
            {
                "marketplace_code": ma["marketplace_code"],
                "marketplace_name": ma["marketplace_name"],
                "operations_count": ma["operations_count"],
                "qty_sold": ma["qty_sold"],
                "revenue": _f(ma["revenue"]),
                "cogs": _f(ma["cogs"]),
                "commission": _f(ma["commission"]),
                "logistics": _f(ma["logistics"]),
                "ads": _f(ma["ads"]),
                "other_expense": _f(ma["other_expense"]),
                "total_expenses": _f(ma["total_expenses"]),
                "profit": _f(ma["profit"]),
                "margin_pct": _pct(ma["profit"], ma["revenue"]),
            }
        )

    # 4. Итоговые KPI
    total_rev = sum((to_money(r["revenue"]) for r in matrix_rows), Decimal("0.00"))
    total_cogs = sum((to_money(r["cogs"]) for r in matrix_rows), Decimal("0.00"))
    total_com = sum((to_money(r["commission"]) for r in matrix_rows), Decimal("0.00"))
    total_log = sum((to_money(r["logistics"]) for r in matrix_rows), Decimal("0.00"))
    total_ads = sum((to_money(r["ads"]) for r in matrix_rows), Decimal("0.00"))
    total_oth = sum((to_money(r["other_expense"]) for r in matrix_rows), Decimal("0.00"))
    total_exp = total_com + total_log + total_ads + total_oth
    total_gross = total_rev - total_cogs
    total_profit = total_rev - total_cogs - total_exp
    total_qty_sold = sum(r["qty_sold"] for r in matrix_rows)
    total_ops = sum(r["operations_count"] for r in matrix_rows)

    total_stock_qty = sum(b["remaining_qty"] for b in inventory_batches)
    total_stock_val = sum((to_money(b["remaining_value"]) for b in inventory_batches), Decimal("0.00"))
    total_purchased_val = sum((to_money(b["total_cost"]) for b in inventory_batches), Decimal("0.00"))
    all_consumed_val = sum(
        (to_money(b["consumed_qty"]) * to_money(b["unit_cost"]) for b in inventory_batches),
        Decimal("0.00"),
    )

    # Проверка балансового тождества: Закупки = COGS(на дату) + Остатки(на дату)
    balance_diff = to_money(total_purchased_val - all_consumed_val - total_stock_val)

    kpis = {
        "operations_count": total_ops,
        "qty_sold": total_qty_sold,
        "revenue": _f(total_rev),
        "cogs": _f(total_cogs),
        "gross_profit": _f(total_gross),
        "gross_margin_pct": _pct(total_gross, total_rev),
        "commission": _f(total_com),
        "logistics": _f(total_log),
        "ads": _f(total_ads),
        "other_expense": _f(total_oth),
        "total_expenses": _f(total_exp),
        "profit": _f(total_profit),
        "margin_pct": _pct(total_profit, total_rev),
        "stock_qty": total_stock_qty,
        "stock_value": _f(total_stock_val),
        "purchased_value": _f(total_purchased_val),
        "balance_check_ok": balance_diff == Decimal("0.00"),
        "balance_diff": _f(balance_diff),
    }

    # 5. Последние события outbox (для демонстрации расширяемости)
    outbox_rows = db.scalars(select(OutboxEvent).order_by(OutboxEvent.id.desc()).limit(20)).all()
    outbox_events = [
        {
            "id": ev.id,
            "event_type": ev.event_type,
            "aggregate_id": ev.aggregate_id,
            "payload_json": ev.payload_json,
            "created_at": ev.created_at.strftime("%Y-%m-%d %H:%M:%S"),
            "processed": ev.processed_at is not None,
        }
        for ev in outbox_rows
    ]

    # Доступный диапазон дат (для UI-подсказок)
    all_receipt_dates = db.scalars(select(StockReceipt.receipt_date)).all()
    all_sale_dates = db.scalars(select(Sale.sale_date).where(Sale.is_active.is_(True))).all()
    all_dates = sorted(set(all_receipt_dates) | set(all_sale_dates))

    return {
        "filters": {
            "date_from": date_from.isoformat() if date_from else None,
            "date_to": date_to.isoformat() if date_to else None,
            "min_available_date": all_dates[0].isoformat() if all_dates else None,
            "max_available_date": all_dates[-1].isoformat() if all_dates else None,
        },
        "kpis": kpis,
        "insights": _build_insights(kpis, by_product, by_marketplace, sales_details),
        "by_product": by_product,
        "by_marketplace": by_marketplace,
        "matrix_sql_report": matrix_rows,
        "sales": sales_details,
        "inventory_batches": inventory_batches,
        "outbox_events": outbox_events,
    }
