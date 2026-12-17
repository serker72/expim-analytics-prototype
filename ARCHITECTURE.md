# Задание №1. Архитектура и структура данных

Визуальные версии схем (открываются без поддержки Mermaid):
* Архитектура системы: [`docs/architecture.png`](docs/architecture.png)
* ER-диаграмма базы данных: [`docs/er_diagram.png`](docs/er_diagram.png)
* Полный SQL DDL для PostgreSQL 17: [`sql/schema_postgresql.sql`](sql/schema_postgresql.sql)

---

## 1. Архитектура системы

```mermaid
flowchart LR
    subgraph Sources["1. Источники данных"]
        OZ["Ozon Seller API"]
        WB["Wildberries API"]
        MAN["Ручной ввод / 1С / Закупки"]
    end

    subgraph Ingestion["2. Контур приёма (Staging)"]
        ADP["Адаптеры площадок<br/>(Adapter / Strategy)"]
        RAW["raw_marketplace_events<br/>(JSONB + external_id + SHA-256)"]
        SYNC["sync_watermarks / DLQ<br/>(сверка полноты и алерты)"]
    end

    subgraph Core["3. Ядро данных (PostgreSQL / SQLite в MVP)"]
        CAT["products ↔ marketplace_listings<br/>marketplaces"]
        LED["Журнал операций<br/>stock_receipts · sales · financial_expenses"]
        FIFO["FIFO Engine<br/>→ fifo_allocations (проекция)"]
        OUT["outbox_events<br/>(Transactional Outbox)"]
    end

    subgraph Consumers["4. API, UI и будущие модули"]
        API["FastAPI Backend<br/>sql/report_pnl.sql · REST"]
        UI["Управленческий дашборд"]
        BUS["RabbitMQ (FastStream)<br/>+ Redis кэш"]
        EXT["Закупки · Склад · ДДС/ОПиУ<br/>Telegram-алерты · AI-агенты (MCP)"]
    end

    OZ --> ADP
    WB --> ADP
    ADP --> RAW --> LED
    RAW -.-> SYNC
    MAN -.->|"REST / формы"| LED
    CAT --> LED
    LED --> FIFO
    FIFO --> OUT
    FIFO -->|"SQL-витрины"| API --> UI
    OUT --> BUS --> EXT
```

---

## 2. Основные сущности и их взаимосвязи (ER-модель)

```mermaid
erDiagram
    products ||--o{ marketplace_listings : "маппится на площадки"
    marketplaces ||--o{ marketplace_listings : "содержит карточки"
    marketplaces ||--o{ raw_marketplace_events : "присылает события"
    products ||--o{ stock_receipts : "поступает партиями"
    products ||--o{ sales : "продаётся"
    marketplaces ||--o{ sales : "площадка продажи"
    marketplace_listings |o--o{ sales : "внешняя карточка"
    sales ||--o{ financial_expenses : "прямые расходы"
    products |o--o{ financial_expenses : "расходы на SKU"
    marketplaces |o--o{ financial_expenses : "расходы площадки"
    stock_receipts ||--o{ fifo_allocations : "источник себестоимости"
    sales ||--o{ fifo_allocations : "списание по FIFO"
```

### Связь поступлений, товаров, продаж и финансовых операций

1. **Единый справочник `products` и маппинг `marketplace_listings`:** один внутренний товар (`internal_sku`) может иметь разные внешние артикулы/ID на Ozon (`offer_id`, `product_id`) и Wildberries (`nmId`, `barcode`). Аналитика всегда считается по внутреннему `product_id`, поэтому продажи с обеих площадок корректно сходятся в единую очередь FIFO.
2. **Партии закупок (`stock_receipts`):** каждое поступление хранится отдельной записью с датой, количеством и закупочной ценой. Один товар может закупаться неограниченное число раз по разным ценам.
3. **Продажи и возвраты (`sales`):** единый реестр реализаций со ссылкой на `product_id`, `marketplace_id` и опционально `listing_id`. Поля `revision` и `is_active` поддерживают безопасное версионирование при изменении данных маркетплейсом задним числом.
4. **Финансовые операции (`financial_expenses`):** комиссия, логистика, реклама, хранение и прочие начисления. В прототипе расходы привязаны напрямую к `sale_id`, а nullable-поля `product_id` и `marketplace_id` позволяют в будущем фиксировать общие расходы (хранение, бренд-реклама), не привязанные к конкретному заказу.
5. **FIFO-аллокации (`fifo_allocations`):** таблица-связка *«продажа ↔ партия поступления»* с точным количеством и стоимостью списания. Это **пересчитываемая проекция**, а не единственный источник правды.

*(Полный SQL-код создания всех таблиц, ограничений целостности и индексов находится в [`sql/schema_postgresql.sql`](sql/schema_postgresql.sql).)*

---

## 3. Интеграция с API Ozon и Wildberries

* **Паттерн Adapter / Strategy:** под каждый маркетплейс выделяется независимый адаптер (Ozon Seller API, Wildberries API). Он отвечает за авторизацию, пагинацию, лимиты запросов (`rate limiter`), таймауты, `retry` с exponential backoff и приведение ответов к единому внутреннему контракту.
* **Буфер сырых данных (`raw_marketplace_events`):** входящие записи сначала сохраняются в исходном виде с уникальным ключом `(marketplace_id, event_type, external_id)` и `payload_hash` (SHA-256). Это даёт идемпотентность при повторных опросах и возможность перепарсить историю при изменении бизнес-правил без повторного обращения к API.
* **Обработка изменений задним числом:** регулярный опрос выполняется скользящим окном (например, последние 14–30 дней для финочётов). Если `external_id` уже известен, но `payload_hash` изменился, создаётся новая ревизия (`revision + 1`, старая помечается `is_active = FALSE`) и запускается точечный пересчёт FIFO только по затронутым `product_id`.

---

## 4. Расширяемость без переработки ядра

* **Нормализованное ядро как контракт:** все будущие модули (закупки, складской учёт, ДДС/ОПиУ, ABC/XYZ-аналитика, AI-ассистенты) читают единые таблицы/аналитические витрины, не дублируя справочники и логику себестоимости.
* **Transactional Outbox (`outbox_events`):** в прототипе каждая мутация (добавление поступления, продажи, пересчёт FIFO) атомарно пишет событие в `outbox_events`. При переходе к микросервисному контуру воркер публикует события в брокер (RabbitMQ / FastStream), а новые модули просто подписываются на нужные типы событий (`sale.recorded`, `fifo.recalculated`).
* **AI-агенты как read-only слой:** поверх SQL-витрин и REST API подключается сервис инструментов (например, через MCP), который предоставляет агентам безопасный доступ на чтение для ежедневных сводок, поиска аномалий и ответов на вопросы собственника без прямого доступа к модификации учёта.

---

## 5. Краткое обоснование ключевых технических решений

1. **`fifo_allocations` вместо счётчика `remaining_qty` в `stock_receipts`:** мутируемый остаток в партии ломается при вставке поступления задним числом, отмене или корректировке отчёта МП. Пересчёт проекции по `(date, created_at, id)` одного `product_id` детерминирован, прост в аудите и обеспечивает прозрачный drill-down до каждой партии.
2. **Фильтр периода строго после FIFO:** FIFO всегда считается по полной хронологии SKU; фильтр дат применяется к отображаемым продажам и отсечению остатков на конечную дату.
3. **Предварительная агрегация в `sql/report_pnl.sql` (CTE):** при списании одной продажи из двух партий (как Ozon `05.12`) и наличии трёх статей расходов наивный `LEFT JOIN` даёт 6 строк вместо 1 и завышает выручку/затраты. CTE `alloc_by_sale` и `exp_by_sale` полностью исключают fan-out.
4. **Арифметика в `Decimal` (`NUMERIC(12, 2)`):** исключает ошибки округления чисел с плавающей точкой (`float`) в финансовых отчётах.
5. **Стек MVP (FastAPI + SQLite + Jinja2/Tailwind/Chart.js):** минимальное время запуска без сборки фронтенда и внешней СУБД, при этом SQLAlchemy 2.0, схема БД и SQL-отчёты спроектированы для плавного перехода на PostgreSQL 17.
