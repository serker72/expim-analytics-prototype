-- Управленческий отчёт P&L в разрезе (маркетплейс × товар) за выбранный период.
-- Ключевая особенность:
--   1. Себестоимость берётся из fifo_allocations, уже рассчитанных по ПОЛНОЙ истории SKU.
--      Фильтр по периоду (date_from, date_to) применяется только к итоговым строкам,
--      поэтому срез 06.12–07.12 корректно показывает себестоимость WB = 1 000 ₽, а не 800 ₽.
--   2. Предварительная агрегация alloc_by_sale и exp_by_sale исключает fan-out
--      (задвоение выручки/расходов при списании продажи из нескольких партий FIFO).
-- Запрос совместим с SQLite 3.x и PostgreSQL 14+ (через SQLAlchemy text()).

WITH alloc_by_sale AS (
    SELECT
        sale_id,
        SUM(quantity_used) AS fifo_qty,
        SUM(total_cost) AS cogs
    FROM fifo_allocations
    GROUP BY sale_id
),
exp_by_sale AS (
    SELECT
        sale_id,
        SUM(CASE WHEN category = 'commission' THEN amount ELSE 0 END) AS commission,
        SUM(CASE WHEN category = 'logistics' THEN amount ELSE 0 END) AS logistics,
        SUM(CASE WHEN category = 'ads' THEN amount ELSE 0 END) AS ads,
        SUM(CASE WHEN category NOT IN ('commission', 'logistics', 'ads') THEN amount ELSE 0 END) AS other_expense,
        SUM(amount) AS total_expenses
    FROM financial_expenses
    WHERE sale_id IS NOT NULL
    GROUP BY sale_id
),
sales_enriched AS (
    SELECT
        s.id AS sale_id,
        s.sale_date,
        s.product_id,
        p.internal_sku,
        p.name AS product_name,
        s.marketplace_id,
        m.code AS marketplace_code,
        m.name AS marketplace_name,
        s.quantity,
        s.unit_price,
        (s.quantity * s.unit_price) AS revenue,
        COALESCE(a.cogs, 0) AS cogs,
        COALESCE(e.commission, 0) AS commission,
        COALESCE(e.logistics, 0) AS logistics,
        COALESCE(e.ads, 0) AS ads,
        COALESCE(e.other_expense, 0) AS other_expense,
        COALESCE(e.total_expenses, 0) AS total_expenses
    FROM sales s
    JOIN products p ON p.id = s.product_id
    JOIN marketplaces m ON m.id = s.marketplace_id
    LEFT JOIN alloc_by_sale a ON a.sale_id = s.id
    LEFT JOIN exp_by_sale e ON e.sale_id = s.id
    WHERE s.is_active
      AND s.sale_type = 'sale'
      AND (:date_from IS NULL OR s.sale_date >= :date_from)
      AND (:date_to IS NULL OR s.sale_date <= :date_to)
)
SELECT
    marketplace_code,
    marketplace_name,
    product_id,
    internal_sku,
    product_name,
    COUNT(sale_id) AS operations_count,
    SUM(quantity) AS qty_sold,
    ROUND(SUM(revenue), 2) AS revenue,
    ROUND(SUM(cogs), 2) AS cogs,
    ROUND(SUM(commission), 2) AS commission,
    ROUND(SUM(logistics), 2) AS logistics,
    ROUND(SUM(ads), 2) AS ads,
    ROUND(SUM(other_expense), 2) AS other_expense,
    ROUND(SUM(total_expenses), 2) AS total_expenses,
    ROUND(SUM(revenue - cogs - total_expenses), 2) AS profit,
    CASE
        WHEN SUM(revenue) > 0
        THEN ROUND(SUM(revenue - cogs - total_expenses) * 100.0 / SUM(revenue), 2)
        ELSE 0
    END AS margin_pct
FROM sales_enriched
GROUP BY marketplace_code, marketplace_name, product_id, internal_sku, product_name
ORDER BY marketplace_code, internal_sku;
