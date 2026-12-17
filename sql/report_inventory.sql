-- Остатки товаров и их стоимость по партиям FIFO на указанную дату (as_of_date).
-- Если as_of_date IS NULL, возвращаются текущие остатки по всей истории операций.
-- Балансовое тождество: SUM(receipt_qty * unit_cost) - SUM(consumed_qty * unit_cost) = stock_value.

WITH consumed_by_receipt AS (
    SELECT
        fa.receipt_id,
        SUM(fa.quantity_used) AS consumed_qty
    FROM fifo_allocations fa
    JOIN sales s ON s.id = fa.sale_id
    WHERE s.is_active
      AND s.sale_type = 'sale'
      AND (:as_of_date IS NULL OR s.sale_date <= :as_of_date)
    GROUP BY fa.receipt_id
)
SELECT
    r.id AS receipt_id,
    r.receipt_date,
    p.id AS product_id,
    p.internal_sku,
    p.name AS product_name,
    COALESCE(r.supplier, '—') AS supplier,
    r.quantity AS received_qty,
    COALESCE(c.consumed_qty, 0) AS consumed_qty,
    (r.quantity - COALESCE(c.consumed_qty, 0)) AS remaining_qty,
    ROUND(r.unit_cost, 2) AS unit_cost,
    ROUND(r.quantity * r.unit_cost, 2) AS total_cost,
    ROUND((r.quantity - COALESCE(c.consumed_qty, 0)) * r.unit_cost, 2) AS remaining_value
FROM stock_receipts r
JOIN products p ON p.id = r.product_id
LEFT JOIN consumed_by_receipt c ON c.receipt_id = r.id
WHERE (:as_of_date IS NULL OR r.receipt_date <= :as_of_date)
ORDER BY r.receipt_date, r.created_at, r.id;
