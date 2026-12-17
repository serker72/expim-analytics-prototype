-- EXPIM: Целевая схема БД для PostgreSQL 17
-- Прототип использует совместимое ядро на SQLite; миграция в продакшн
-- выполняется через Alembic без переработки бизнес-логики FIFO и SQL-отчётов.

CREATE TABLE products (
    id           BIGSERIAL PRIMARY KEY,
    internal_sku VARCHAR(64) NOT NULL UNIQUE,
    name         VARCHAR(255) NOT NULL,
    category     VARCHAR(128),
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE marketplaces (
    id   BIGSERIAL PRIMARY KEY,
    code VARCHAR(32) NOT NULL UNIQUE, -- 'ozon', 'wb'
    name VARCHAR(64) NOT NULL
);

CREATE TABLE marketplace_listings (
    id             BIGSERIAL PRIMARY KEY,
    product_id     BIGINT NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
    marketplace_id BIGINT NOT NULL REFERENCES marketplaces(id) ON DELETE RESTRICT,
    external_sku   VARCHAR(128) NOT NULL, -- Ozon offer_id / WB nmId или barcode
    external_id    VARCHAR(128),
    UNIQUE (marketplace_id, external_sku)
);

-- Сырые ответы API маркетплейсов (идемпотентность и аудит изменений задним числом)
CREATE TABLE raw_marketplace_events (
    id             BIGSERIAL PRIMARY KEY,
    marketplace_id BIGINT NOT NULL REFERENCES marketplaces(id) ON DELETE RESTRICT,
    event_type     VARCHAR(64) NOT NULL,  -- 'sale', 'return', 'expense', 'adjustment'
    external_id    VARCHAR(128) NOT NULL, -- posting_number / srid / id строки финотчёта
    payload_hash   CHAR(64) NOT NULL,     -- SHA-256 полезной нагрузки
    payload_json   JSONB NOT NULL,
    occurred_at    DATE NOT NULL,
    ingested_at    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (marketplace_id, event_type, external_id)
);

CREATE TABLE stock_receipts (
    id           BIGSERIAL PRIMARY KEY,
    product_id   BIGINT NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
    receipt_date DATE NOT NULL,
    quantity     INTEGER NOT NULL CHECK (quantity > 0),
    unit_cost    NUMERIC(12, 2) NOT NULL CHECK (unit_cost >= 0),
    supplier     VARCHAR(255),
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE sales (
    id             BIGSERIAL PRIMARY KEY,
    marketplace_id BIGINT NOT NULL REFERENCES marketplaces(id) ON DELETE RESTRICT,
    product_id     BIGINT NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
    listing_id     BIGINT REFERENCES marketplace_listings(id) ON DELETE SET NULL,
    external_id    VARCHAR(128),
    sale_type      VARCHAR(16) NOT NULL DEFAULT 'sale' CHECK (sale_type IN ('sale', 'return')),
    sale_date      DATE NOT NULL,
    quantity       INTEGER NOT NULL CHECK (quantity > 0),
    unit_price     NUMERIC(12, 2) NOT NULL CHECK (unit_price >= 0),
    revision       INTEGER NOT NULL DEFAULT 1,
    is_active      BOOLEAN NOT NULL DEFAULT TRUE,
    created_at     TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE financial_expenses (
    id             BIGSERIAL PRIMARY KEY,
    sale_id        BIGINT REFERENCES sales(id) ON DELETE CASCADE,
    marketplace_id BIGINT REFERENCES marketplaces(id) ON DELETE RESTRICT,
    product_id     BIGINT REFERENCES products(id) ON DELETE RESTRICT,
    expense_date   DATE NOT NULL,
    category       VARCHAR(32) NOT NULL, -- 'commission', 'logistics', 'ads', 'storage', 'other'
    amount         NUMERIC(12, 2) NOT NULL,
    external_id    VARCHAR(128),
    UNIQUE (marketplace_id, category, external_id)
);

-- Пересчитываемая проекция списаний FIFO (не источник правды, всегда можно пересобрать)
CREATE TABLE fifo_allocations (
    id            BIGSERIAL PRIMARY KEY,
    sale_id       BIGINT NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    receipt_id    BIGINT NOT NULL REFERENCES stock_receipts(id) ON DELETE RESTRICT,
    quantity_used INTEGER NOT NULL CHECK (quantity_used > 0),
    unit_cost     NUMERIC(12, 2) NOT NULL CHECK (unit_cost >= 0),
    total_cost    NUMERIC(12, 2) NOT NULL CHECK (total_cost >= 0)
);

-- Transactional Outbox для подключения новых модулей без переработки ядра
CREATE TABLE outbox_events (
    id           BIGSERIAL PRIMARY KEY,
    event_type   VARCHAR(64) NOT NULL, -- 'receipt.created', 'sale.recorded', 'fifo.recalculated'
    aggregate_id BIGINT NOT NULL,
    payload_json JSONB NOT NULL,
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    processed_at TIMESTAMP
);

-- Индексы под аналитику и пересчёт FIFO
CREATE INDEX idx_receipts_fifo ON stock_receipts (product_id, receipt_date, created_at, id);
CREATE INDEX idx_sales_active_period ON sales (sale_date, marketplace_id, product_id) WHERE is_active = TRUE;
CREATE INDEX idx_sales_fifo ON sales (product_id, sale_date, created_at, id) WHERE is_active = TRUE;
CREATE INDEX idx_fifo_alloc_sale ON fifo_allocations (sale_id);
CREATE INDEX idx_fifo_alloc_receipt ON fifo_allocations (receipt_id);
CREATE INDEX idx_expenses_sale ON financial_expenses (sale_id);
CREATE INDEX idx_outbox_unprocessed ON outbox_events (created_at) WHERE processed_at IS NULL;
