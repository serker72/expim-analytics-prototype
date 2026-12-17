(() => {
  "use strict";

  const state = {
    dashboard: null,
    products: [],
    marketplaces: [],
    chartMode: "product",
    pnlChart: null,
    expensesChart: null,
    expandedSales: new Set(),
    sqlLoaded: false,
  };

  const moneyFmt = new Intl.NumberFormat("ru-RU", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  const moneyShortFmt = new Intl.NumberFormat("ru-RU", {
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  });

  function fmtRub(val) {
    const num = Number(val || 0);
    return `${moneyShortFmt.format(num)} ₽`;
  }

  function fmtRubExact(val) {
    const num = Number(val || 0);
    return `${moneyFmt.format(num)} ₽`;
  }

  function fmtPct(val) {
    return `${Number(val || 0).toFixed(2).replace(".", ",")}%`;
  }

  function fmtDate(iso) {
    if (!iso) return "—";
    const parts = String(iso).split("-");
    if (parts.length !== 3) return iso;
    return `${parts[2]}.${parts[1]}.${parts[0]}`;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function mpBadge(code, name) {
    const cls = code === "ozon" ? "badge-ozon" : code === "wb" ? "badge-wb" : "badge-muted";
    return `<span class="badge ${cls}">${escapeHtml(name)}</span>`;
  }

  function profitClass(val) {
    const n = Number(val || 0);
    if (n > 0) return "text-emerald-700 font-semibold";
    if (n < 0) return "text-rose-600 font-semibold";
    return "text-slate-600";
  }

  function showToast(message, type = "success") {
    const el = document.getElementById("toast");
    el.textContent = message;
    el.style.background = type === "error" ? "#dc2626" : "#0f172a";
    el.classList.add("show");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => el.classList.remove("show"), 3800);
  }

  async function apiFetch(url, options = {}) {
    const resp = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      let msg = data.detail || `Ошибка HTTP ${resp.status}`;
      if (Array.isArray(msg)) {
        msg = msg.map((e) => e.msg || JSON.stringify(e)).join("; ");
      }
      throw new Error(msg);
    }
    return data;
  }

  function getFilterParams() {
    const dateFrom = document.getElementById("date-from").value;
    const dateTo = document.getElementById("date-to").value;
    const params = new URLSearchParams();
    if (dateFrom) params.set("date_from", dateFrom);
    if (dateTo) params.set("date_to", dateTo);
    const qs = params.toString();
    return qs ? `?${qs}` : "";
  }

  async function loadCatalogs() {
    const [products, marketplaces] = await Promise.all([
      apiFetch("/api/products"),
      apiFetch("/api/marketplaces"),
    ]);
    state.products = products;
    state.marketplaces = marketplaces;
    fillSelects();
  }

  function fillSelects() {
    const prodOpts = state.products
      .map((p) => `<option value="${p.id}">${escapeHtml(p.name)} (${escapeHtml(p.internal_sku)})</option>`)
      .join("");
    document.getElementById("rec-product").innerHTML = prodOpts;
    document.getElementById("sale-product").innerHTML = prodOpts;

    const mpOpts = state.marketplaces
      .map((m) => `<option value="${m.id}">${escapeHtml(m.name)}</option>`)
      .join("");
    document.getElementById("sale-mp").innerHTML = mpOpts;

    updateSaleHint();
  }

  async function loadDashboard() {
    try {
      const data = await apiFetch(`/api/dashboard${getFilterParams()}`);
      state.dashboard = data;
      renderAll(data);
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function loadSqlText() {
    if (state.sqlLoaded) return;
    try {
      const data = await apiFetch("/api/reports/sql");
      document.getElementById("sql-preview").textContent = data.sql_pnl || "";
      state.sqlLoaded = true;
    } catch (err) {
      document.getElementById("sql-preview").textContent = `Не удалось загрузить SQL: ${err.message}`;
    }
  }

  function renderAll(data) {
    renderKpis(data.kpis, data.filters);
    renderInsights(data.insights);
    renderCharts(data);
    renderProductTable(data.by_product, data.kpis);
    renderMarketplaceTable(data.by_marketplace, data.kpis);
    renderMatrixTable(data.matrix_sql_report, data.kpis);
    renderSalesTable(data.sales);
    renderInventoryTable(data.inventory_batches, data.filters);
    renderOutboxTable(data.outbox_events);
    updateSaleHint();
  }

  function renderKpis(k, filters) {
    const profitEl = document.getElementById("kpi-profit");
    profitEl.textContent = fmtRub(k.profit);
    profitEl.className = `text-2xl font-bold mt-1 tabular-nums ${k.profit >= 0 ? "text-emerald-700" : "text-rose-600"}`;
    document.getElementById("kpi-margin").textContent = fmtPct(k.margin_pct);

    document.getElementById("kpi-revenue").textContent = fmtRub(k.revenue);
    document.getElementById("kpi-volume").textContent = `${k.qty_sold} шт. · ${k.operations_count} опер.`;

    document.getElementById("kpi-cogs").textContent = fmtRub(k.cogs);
    document.getElementById("kpi-gross").textContent = `${fmtRub(k.gross_profit)} (${fmtPct(k.gross_margin_pct)})`;

    document.getElementById("kpi-expenses").textContent = fmtRub(k.total_expenses);
    document.getElementById("kpi-exp-breakdown").textContent =
      `ком. ${moneyShortFmt.format(k.commission)} · лог. ${moneyShortFmt.format(k.logistics)} · рек. ${moneyShortFmt.format(k.ads)}`;

    document.getElementById("kpi-stock-value").textContent = fmtRub(k.stock_value);
    const asOfLabel = filters.date_to ? `на ${fmtDate(filters.date_to)}` : "текущий остаток";
    document.getElementById("kpi-stock-qty").textContent = `${k.stock_qty} шт. (${asOfLabel})`;

    const badge = document.getElementById("balance-badge");
    if (k.balance_check_ok) {
      badge.className = "badge badge-ok";
      badge.textContent = "Баланс ОК";
      badge.title = `Закупки ${fmtRub(k.purchased_value)} = списано FIFO + остатки ${fmtRub(k.stock_value)}`;
    } else {
      badge.className = "badge badge-warn";
      badge.textContent = `Расхождение ${fmtRub(k.balance_diff)}`;
    }
  }

  function renderInsights(insights) {
    const container = document.getElementById("insights-container");
    if (!insights || !insights.length) {
      container.innerHTML = "";
      return;
    }
    const styles = {
      positive: "bg-emerald-50 border-emerald-200 text-emerald-950",
      warning: "bg-amber-50 border-amber-200 text-amber-950",
      info: "bg-indigo-50 border-indigo-200 text-indigo-950",
    };
    container.innerHTML = insights
      .map((item) => {
        const cls = styles[item.level] || styles.info;
        return `
          <div class="rounded-xl border p-3.5 ${cls}">
            <div class="text-xs font-bold mb-1">${escapeHtml(item.title)}</div>
            <div class="text-xs opacity-90 leading-relaxed">${escapeHtml(item.text)}</div>
          </div>
        `;
      })
      .join("");
  }

  function renderCharts(data) {
    const hasChart = typeof Chart !== "undefined";
    document.getElementById("pnlChartFallback").classList.toggle("hidden", hasChart);
    document.getElementById("expensesChartFallback").classList.toggle("hidden", hasChart);
    document.getElementById("pnlChart").classList.toggle("hidden", !hasChart);
    document.getElementById("expensesChart").classList.toggle("hidden", !hasChart);

    // Legend for expenses always rendered
    const k = data.kpis;
    const expParts = [
      { label: "Комиссия МП", val: k.commission, color: "#f59e0b" },
      { label: "Реклама", val: k.ads, color: "#6366f1" },
      { label: "Логистика", val: k.logistics, color: "#0ea5e9" },
    ];
    if (k.other_expense > 0) {
      expParts.push({ label: "Прочие", val: k.other_expense, color: "#94a3b8" });
    }
    const totalExp = k.total_expenses || 0;
    document.getElementById("expenses-legend").innerHTML = expParts
      .map((p) => {
        const share = totalExp > 0 ? ((p.val * 100) / totalExp).toFixed(1).replace(".", ",") : "0,0";
        return `
          <div class="flex items-center justify-between">
            <span class="flex items-center gap-2 text-slate-600">
              <span style="display:inline-block;width:10px;height:10px;border-radius:3px;background:${p.color};"></span>
              ${escapeHtml(p.label)}
            </span>
            <span class="tabular-nums font-semibold text-slate-800">${fmtRub(p.val)} <span class="text-slate-400 font-normal">(${share}%)</span></span>
          </div>
        `;
      })
      .join("");

    if (!hasChart) return;

    // 1. P&L bar chart
    const rows = state.chartMode === "product" ? data.by_product : data.by_marketplace;
    const labels = rows.map((r) => (state.chartMode === "product" ? r.product_name : r.marketplace_name));
    const ctx1 = document.getElementById("pnlChart").getContext("2d");
    if (state.pnlChart) state.pnlChart.destroy();
    state.pnlChart = new Chart(ctx1, {
      type: "bar",
      data: {
        labels,
        datasets: [
          { label: "Выручка", data: rows.map((r) => r.revenue), backgroundColor: "#6366f1", borderRadius: 6 },
          { label: "COGS (FIFO)", data: rows.map((r) => r.cogs), backgroundColor: "#94a3b8", borderRadius: 6 },
          { label: "Расходы МП", data: rows.map((r) => r.total_expenses), backgroundColor: "#f59e0b", borderRadius: 6 },
          { label: "Прибыль", data: rows.map((r) => r.profit), backgroundColor: "#10b981", borderRadius: 6 },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { position: "bottom", labels: { boxWidth: 12, font: { size: 11 } } },
          tooltip: {
            callbacks: {
              label: (ctx) => `${ctx.dataset.label}: ${fmtRub(ctx.parsed.y)}`,
            },
          },
        },
        scales: {
          y: {
            beginAtZero: true,
            ticks: { callback: (v) => `${v} ₽`, font: { size: 11 } },
            grid: { color: "#f1f5f9" },
          },
          x: { grid: { display: false }, ticks: { font: { size: 12, weight: "600" } } },
        },
      },
    });

    // 2. Expenses doughnut chart
    const ctx2 = document.getElementById("expensesChart").getContext("2d");
    if (state.expensesChart) state.expensesChart.destroy();
    const hasData = totalExp > 0;
    state.expensesChart = new Chart(ctx2, {
      type: "doughnut",
      data: {
        labels: hasData ? expParts.map((p) => p.label) : ["Нет расходов"],
        datasets: [
          {
            data: hasData ? expParts.map((p) => p.val) : [1],
            backgroundColor: hasData ? expParts.map((p) => p.color) : ["#e2e8f0"],
            borderWidth: 2,
            borderColor: "#ffffff",
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        cutout: "62%",
        plugins: {
          legend: { display: false },
          tooltip: {
            enabled: hasData,
            callbacks: {
              label: (ctx) => `${ctx.label}: ${fmtRub(ctx.parsed)}`,
            },
          },
        },
      },
    });
  }

  function renderProductTable(rows, k) {
    const tbody = document.getElementById("tbl-products");
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="9" class="text-center text-slate-400 py-5">Нет данных</td></tr>`;
      return;
    }
    const body = rows
      .map(
        (r) => `
      <tr>
        <td>
          <div class="font-semibold text-slate-900">${escapeHtml(r.product_name)}</div>
          <div class="text-xs text-slate-400">${escapeHtml(r.internal_sku)}</div>
        </td>
        <td class="text-right tabular-nums">${r.qty_sold} шт.</td>
        <td class="text-right tabular-nums">${fmtRub(r.revenue)}</td>
        <td class="text-right tabular-nums">${fmtRub(r.cogs)}</td>
        <td class="text-right tabular-nums">${fmtRub(r.total_expenses)}</td>
        <td class="text-right tabular-nums ${profitClass(r.profit)}">${fmtRub(r.profit)}</td>
        <td class="text-right tabular-nums">${r.qty_sold > 0 ? fmtPct(r.margin_pct) : "—"}</td>
        <td class="text-right tabular-nums font-medium">${r.stock_qty} шт.</td>
        <td class="text-right tabular-nums font-semibold text-indigo-700">${fmtRub(r.stock_value)}</td>
      </tr>`
      )
      .join("");
    const total = `
      <tr class="bg-slate-50 font-bold">
        <td>Итого</td>
        <td class="text-right tabular-nums">${k.qty_sold} шт.</td>
        <td class="text-right tabular-nums">${fmtRub(k.revenue)}</td>
        <td class="text-right tabular-nums">${fmtRub(k.cogs)}</td>
        <td class="text-right tabular-nums">${fmtRub(k.total_expenses)}</td>
        <td class="text-right tabular-nums ${profitClass(k.profit)}">${fmtRub(k.profit)}</td>
        <td class="text-right tabular-nums">${k.qty_sold > 0 ? fmtPct(k.margin_pct) : "—"}</td>
        <td class="text-right tabular-nums">${k.stock_qty} шт.</td>
        <td class="text-right tabular-nums text-indigo-700">${fmtRub(k.stock_value)}</td>
      </tr>`;
    tbody.innerHTML = body + total;
  }

  function renderMarketplaceTable(rows, k) {
    const tbody = document.getElementById("tbl-marketplaces");
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="10" class="text-center text-slate-400 py-5">За выбранный период продаж нет</td></tr>`;
      return;
    }
    const body = rows
      .map(
        (r) => `
      <tr>
        <td>${mpBadge(r.marketplace_code, r.marketplace_name)}</td>
        <td class="text-right tabular-nums">${r.operations_count}</td>
        <td class="text-right tabular-nums">${r.qty_sold} шт.</td>
        <td class="text-right tabular-nums">${fmtRub(r.revenue)}</td>
        <td class="text-right tabular-nums">${fmtRub(r.cogs)}</td>
        <td class="text-right tabular-nums">${fmtRub(r.commission)}</td>
        <td class="text-right tabular-nums">${fmtRub(r.logistics)}</td>
        <td class="text-right tabular-nums">${fmtRub(r.ads)}</td>
        <td class="text-right tabular-nums ${profitClass(r.profit)}">${fmtRub(r.profit)}</td>
        <td class="text-right tabular-nums">${fmtPct(r.margin_pct)}</td>
      </tr>`
      )
      .join("");
    const total = `
      <tr class="bg-slate-50 font-bold">
        <td>Итого</td>
        <td class="text-right tabular-nums">${k.operations_count}</td>
        <td class="text-right tabular-nums">${k.qty_sold} шт.</td>
        <td class="text-right tabular-nums">${fmtRub(k.revenue)}</td>
        <td class="text-right tabular-nums">${fmtRub(k.cogs)}</td>
        <td class="text-right tabular-nums">${fmtRub(k.commission)}</td>
        <td class="text-right tabular-nums">${fmtRub(k.logistics)}</td>
        <td class="text-right tabular-nums">${fmtRub(k.ads)}</td>
        <td class="text-right tabular-nums ${profitClass(k.profit)}">${fmtRub(k.profit)}</td>
        <td class="text-right tabular-nums">${fmtPct(k.margin_pct)}</td>
      </tr>`;
    tbody.innerHTML = body + total;
  }

  function renderMatrixTable(rows, k) {
    const tbody = document.getElementById("tbl-matrix");
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="10" class="text-center text-slate-400 py-5">За выбранный период строк нет</td></tr>`;
      return;
    }
    const body = rows
      .map(
        (r) => `
      <tr>
        <td>${mpBadge(r.marketplace_code, r.marketplace_name)}</td>
        <td class="font-medium text-slate-900">${escapeHtml(r.product_name)} <span class="text-xs text-slate-400">(${escapeHtml(r.internal_sku)})</span></td>
        <td class="text-right tabular-nums">${r.qty_sold}</td>
        <td class="text-right tabular-nums">${fmtRub(r.revenue)}</td>
        <td class="text-right tabular-nums">${fmtRub(r.cogs)}</td>
        <td class="text-right tabular-nums">${fmtRub(r.commission)}</td>
        <td class="text-right tabular-nums">${fmtRub(r.logistics)}</td>
        <td class="text-right tabular-nums">${fmtRub(r.ads)}</td>
        <td class="text-right tabular-nums ${profitClass(r.profit)}">${fmtRub(r.profit)}</td>
        <td class="text-right tabular-nums">${fmtPct(r.margin_pct)}</td>
      </tr>`
      )
      .join("");
    const total = `
      <tr class="bg-slate-50 font-bold">
        <td colspan="2">Итого по SQL-отчёту</td>
        <td class="text-right tabular-nums">${k.qty_sold}</td>
        <td class="text-right tabular-nums">${fmtRub(k.revenue)}</td>
        <td class="text-right tabular-nums">${fmtRub(k.cogs)}</td>
        <td class="text-right tabular-nums">${fmtRub(k.commission)}</td>
        <td class="text-right tabular-nums">${fmtRub(k.logistics)}</td>
        <td class="text-right tabular-nums">${fmtRub(k.ads)}</td>
        <td class="text-right tabular-nums ${profitClass(k.profit)}">${fmtRub(k.profit)}</td>
        <td class="text-right tabular-nums">${fmtPct(k.margin_pct)}</td>
      </tr>`;
    tbody.innerHTML = body + total;
  }

  function renderSalesTable(rows) {
    const tbody = document.getElementById("tbl-sales");
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="11" class="text-center text-slate-400 py-6">За выбранный период продаж нет</td></tr>`;
      return;
    }
    tbody.innerHTML = rows
      .map((s) => {
        const isOpen = state.expandedSales.has(s.sale_id);
        const batchRows = s.fifo_batches
          .map(
            (b) => `
          <tr>
            <td class="text-xs">${fmtDate(b.receipt_date)}</td>
            <td class="text-xs text-slate-500">${escapeHtml(b.supplier)}</td>
            <td class="text-xs text-right tabular-nums">${b.quantity_used} шт.</td>
            <td class="text-xs text-right tabular-nums">${fmtRub(b.unit_cost)}</td>
            <td class="text-xs text-right tabular-nums font-semibold">${fmtRub(b.total_cost)}</td>
          </tr>`
          )
          .join("");

        return `
        <tr class="clickable cursor-pointer" data-sale-id="${s.sale_id}">
          <td class="text-slate-400 font-bold text-center">${isOpen ? "▾" : "▸"}</td>
          <td class="tabular-nums font-medium">${fmtDate(s.sale_date)}</td>
          <td>${mpBadge(s.marketplace_code, s.marketplace_name)}</td>
          <td>
            <div class="font-semibold text-slate-900">${escapeHtml(s.product_name)}</div>
            <div class="text-xs text-slate-400">${escapeHtml(s.external_id)}</div>
          </td>
          <td class="text-right tabular-nums">${s.quantity} шт.</td>
          <td class="text-right tabular-nums">${fmtRub(s.unit_price)}</td>
          <td class="text-right tabular-nums">${fmtRub(s.revenue)}</td>
          <td class="text-right tabular-nums font-medium">${fmtRub(s.cogs)}</td>
          <td class="text-right tabular-nums">${fmtRub(s.total_expenses)}</td>
          <td class="text-right tabular-nums ${profitClass(s.profit)}">${fmtRub(s.profit)}</td>
          <td class="text-right tabular-nums">${fmtPct(s.margin_pct)}</td>
        </tr>
        <tr class="${isOpen ? "" : "hidden"} bg-slate-50">
          <td colspan="11" class="p-4">
            <div class="grid grid-cols-1 md:grid-cols-3 gap-4">
              <div class="bg-white rounded-lg border border-slate-200 p-3 md:col-span-2">
                <div class="text-xs font-bold text-slate-700 mb-2">Списание партий по FIFO (средняя себестоимость ${fmtRubExact(s.avg_unit_cost)} / шт.)</div>
                <table>
                  <thead>
                    <tr>
                      <th>Дата партии</th>
                      <th>Поставщик</th>
                      <th class="text-right">Списано</th>
                      <th class="text-right">Цена закупки</th>
                      <th class="text-right">Сумма</th>
                    </tr>
                  </thead>
                  <tbody>${batchRows}</tbody>
                </table>
              </div>
              <div class="bg-white rounded-lg border border-slate-200 p-3 space-y-1.5 text-xs">
                <div class="font-bold text-slate-700 mb-2">Сборка финансового результата</div>
                <div class="flex justify-between"><span>Выручка (${s.quantity} × ${fmtRub(s.unit_price)}):</span><strong class="tabular-nums">${fmtRub(s.revenue)}</strong></div>
                <div class="flex justify-between text-slate-600"><span>− Себестоимость (FIFO):</span><span class="tabular-nums">${fmtRub(s.cogs)}</span></div>
                <div class="flex justify-between border-t border-slate-100 pt-1"><span>= Валовая прибыль:</span><strong class="tabular-nums">${fmtRub(s.gross_profit)}</strong></div>
                <div class="flex justify-between text-slate-600 pt-1"><span>− Комиссия МП:</span><span class="tabular-nums">${fmtRub(s.commission)}</span></div>
                <div class="flex justify-between text-slate-600"><span>− Логистика:</span><span class="tabular-nums">${fmtRub(s.logistics)}</span></div>
                <div class="flex justify-between text-slate-600"><span>− Реклама:</span><span class="tabular-nums">${fmtRub(s.ads)}</span></div>
                ${s.other_expense > 0 ? `<div class="flex justify-between text-slate-600"><span>− Прочие:</span><span class="tabular-nums">${fmtRub(s.other_expense)}</span></div>` : ""}
                <div class="flex justify-between border-t border-slate-200 pt-1.5 text-sm">
                  <span class="font-bold">Чистая прибыль:</span>
                  <strong class="tabular-nums ${profitClass(s.profit)}">${fmtRub(s.profit)} (${fmtPct(s.margin_pct)})</strong>
                </div>
              </div>
            </div>
          </td>
        </tr>`;
      })
      .join("");

    tbody.querySelectorAll("tr.clickable").forEach((tr) => {
      tr.addEventListener("click", () => {
        const id = Number(tr.dataset.saleId);
        if (state.expandedSales.has(id)) state.expandedSales.delete(id);
        else state.expandedSales.add(id);
        renderSalesTable(state.dashboard.sales);
      });
    });
  }

  function renderInventoryTable(rows, filters) {
    const sub = document.getElementById("inventory-subtitle");
    sub.textContent = filters.date_to
      ? `Отчёт sql/report_inventory.sql · состояние партий на ${fmtDate(filters.date_to)}`
      : "Отчёт sql/report_inventory.sql · текущее состояние всех партий";

    const tbody = document.getElementById("tbl-inventory");
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="10" class="text-center text-slate-400 py-5">Поступлений на эту дату нет</td></tr>`;
      return;
    }
    const statusBadge = {
      exhausted: "badge-muted",
      partial: "badge-warn",
      full: "badge-ok",
    };
    const sumRec = rows.reduce((a, b) => a + b.received_qty, 0);
    const sumCons = rows.reduce((a, b) => a + b.consumed_qty, 0);
    const sumRem = rows.reduce((a, b) => a + b.remaining_qty, 0);
    const sumTotalCost = rows.reduce((a, b) => a + b.total_cost, 0);
    const sumRemVal = rows.reduce((a, b) => a + b.remaining_value, 0);

    tbody.innerHTML =
      rows
        .map(
          (r) => `
      <tr>
        <td class="tabular-nums font-medium">${fmtDate(r.receipt_date)}</td>
        <td>
          <div class="font-semibold text-slate-900">${escapeHtml(r.product_name)}</div>
          <div class="text-xs text-slate-400">${escapeHtml(r.internal_sku)}</div>
        </td>
        <td class="text-slate-600">${escapeHtml(r.supplier)}</td>
        <td class="text-right tabular-nums">${r.received_qty} шт.</td>
        <td class="text-right tabular-nums text-slate-500">${r.consumed_qty} шт.</td>
        <td class="text-right tabular-nums font-semibold">${r.remaining_qty} шт.</td>
        <td class="text-right tabular-nums">${fmtRub(r.unit_cost)}</td>
        <td class="text-right tabular-nums">${fmtRub(r.total_cost)}</td>
        <td class="text-right tabular-nums font-semibold text-indigo-700">${fmtRub(r.remaining_value)}</td>
        <td><span class="badge ${statusBadge[r.status] || "badge-muted"}">${escapeHtml(r.status_label)}</span></td>
      </tr>`
        )
        .join("") +
      `
      <tr class="bg-slate-50 font-bold">
        <td colspan="3">Итого по партиям</td>
        <td class="text-right tabular-nums">${sumRec} шт.</td>
        <td class="text-right tabular-nums">${sumCons} шт.</td>
        <td class="text-right tabular-nums">${sumRem} шт.</td>
        <td class="text-right">—</td>
        <td class="text-right tabular-nums">${fmtRub(sumTotalCost)}</td>
        <td class="text-right tabular-nums text-indigo-700">${fmtRub(sumRemVal)}</td>
        <td></td>
      </tr>`;
  }

  function renderOutboxTable(events) {
    const tbody = document.getElementById("tbl-outbox");
    if (!events || !events.length) {
      tbody.innerHTML = `<tr><td colspan="5" class="text-center text-slate-400 py-5">Событий пока нет</td></tr>`;
      return;
    }
    tbody.innerHTML = events
      .map(
        (ev) => `
      <tr>
        <td class="tabular-nums text-slate-500">#${ev.id}</td>
        <td class="tabular-nums text-xs text-slate-600">${escapeHtml(ev.created_at)}</td>
        <td><span class="badge badge-muted">${escapeHtml(ev.event_type)}</span></td>
        <td class="tabular-nums text-xs">${ev.aggregate_id}</td>
        <td><code class="text-xs text-slate-700 break-all">${escapeHtml(ev.payload_json)}</code></td>
      </tr>`
      )
      .join("");
  }

  function updateSaleHint() {
    if (!state.dashboard) return;
    const pid = Number(document.getElementById("sale-product").value);
    const prod = state.dashboard.by_product.find((p) => p.product_id === pid);
    const hint = document.getElementById("sale-stock-hint");
    if (prod) {
      hint.textContent = `Остаток в системе (на конечную дату фильтра): ${prod.stock_qty} шт.`;
    } else {
      hint.textContent = "";
    }
    updateSalePreview();
  }

  function updateSalePreview() {
    const qty = Number(document.getElementById("sale-qty").value || 0);
    const price = Number(document.getElementById("sale-price").value || 0);
    const com = Number(document.getElementById("sale-commission").value || 0);
    const log = Number(document.getElementById("sale-logistics").value || 0);
    const ads = Number(document.getElementById("sale-ads").value || 0);
    const rev = qty * price;
    const exp = com + log + ads;
    document.getElementById("sale-preview").textContent =
      `Расчётная выручка: ${fmtRub(rev)} · Сумма расходов: ${fmtRub(exp)} · До вычета FIFO: ${fmtRub(rev - exp)}`;
  }

  function openModal(id) {
    const errId = id === "modal-receipt" ? "receipt-error" : "sale-error";
    document.getElementById(errId).classList.add("hidden");
    document.getElementById(id).classList.add("open");
    if (id === "modal-sale") updateSaleHint();
  }

  function closeModal(id) {
    document.getElementById(id).classList.remove("open");
  }

  function bindEvents() {
    // Tabs
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        const target = btn.dataset.tab;
        ["overview", "sales", "inventory", "sql"].forEach((t) => {
          document.getElementById(`tab-${t}`).classList.toggle("hidden", t !== target);
        });
        if (target === "sql") loadSqlText();
      });
    });

    // Filters
    document.getElementById("btn-apply-filter").addEventListener("click", () => {
      document.querySelectorAll(".preset-chip[data-from]").forEach((c) => c.classList.remove("active"));
      loadDashboard();
    });

    document.getElementById("btn-clear-filter").addEventListener("click", () => {
      document.getElementById("date-from").value = "";
      document.getElementById("date-to").value = "";
      document.querySelectorAll(".preset-chip[data-from]").forEach((c) => {
        c.classList.toggle("active", c.dataset.from === "" && c.dataset.to === "");
      });
      loadDashboard();
    });

    document.querySelectorAll(".preset-chip[data-from]").forEach((chip) => {
      chip.addEventListener("click", () => {
        document.querySelectorAll(".preset-chip[data-from]").forEach((c) => c.classList.remove("active"));
        chip.classList.add("active");
        document.getElementById("date-from").value = chip.dataset.from;
        document.getElementById("date-to").value = chip.dataset.to;
        loadDashboard();
      });
    });

    // Chart mode toggle
    document.getElementById("chart-mode-product").addEventListener("click", () => {
      state.chartMode = "product";
      document.getElementById("chart-mode-product").classList.add("active");
      document.getElementById("chart-mode-mp").classList.remove("active");
      if (state.dashboard) renderCharts(state.dashboard);
    });
    document.getElementById("chart-mode-mp").addEventListener("click", () => {
      state.chartMode = "marketplace";
      document.getElementById("chart-mode-mp").classList.add("active");
      document.getElementById("chart-mode-product").classList.remove("active");
      if (state.dashboard) renderCharts(state.dashboard);
    });

    // Modals open/close
    document.getElementById("btn-open-receipt").addEventListener("click", () => openModal("modal-receipt"));
    document.getElementById("btn-open-receipt-inline").addEventListener("click", () => openModal("modal-receipt"));
    document.getElementById("btn-open-sale").addEventListener("click", () => openModal("modal-sale"));

    document.querySelectorAll("[data-close]").forEach((btn) => {
      btn.addEventListener("click", () => closeModal(btn.dataset.close));
    });
    document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
      backdrop.addEventListener("click", (e) => {
        if (e.target === backdrop) backdrop.classList.remove("open");
      });
    });

    // Inline create product
    document.getElementById("toggle-new-product").addEventListener("click", () => {
      document.getElementById("new-product-box").classList.toggle("hidden");
    });

    document.getElementById("btn-create-product").addEventListener("click", async () => {
      const sku = document.getElementById("new-prod-sku").value.trim();
      const name = document.getElementById("new-prod-name").value.trim();
      const errBox = document.getElementById("receipt-error");
      errBox.classList.add("hidden");
      if (!sku || !name) {
        errBox.textContent = "Заполните артикул и название нового товара.";
        errBox.classList.remove("hidden");
        return;
      }
      try {
        const created = await apiFetch("/api/products", {
          method: "POST",
          body: JSON.stringify({ internal_sku: sku, name }),
        });
        await loadCatalogs();
        document.getElementById("rec-product").value = String(created.id);
        document.getElementById("new-prod-sku").value = "";
        document.getElementById("new-prod-name").value = "";
        document.getElementById("new-product-box").classList.add("hidden");
        showToast(`Создан товар «${created.name}»`);
      } catch (err) {
        errBox.textContent = err.message;
        errBox.classList.remove("hidden");
      }
    });

    // Submit receipt
    document.getElementById("form-receipt").addEventListener("submit", async (e) => {
      e.preventDefault();
      const errBox = document.getElementById("receipt-error");
      errBox.classList.add("hidden");
      try {
        const res = await apiFetch("/api/receipts", {
          method: "POST",
          body: JSON.stringify({
            product_id: Number(document.getElementById("rec-product").value),
            receipt_date: document.getElementById("rec-date").value,
            quantity: Number(document.getElementById("rec-qty").value),
            unit_cost: Number(document.getElementById("rec-cost").value),
            supplier: document.getElementById("rec-supplier").value.trim() || null,
          }),
        });
        closeModal("modal-receipt");
        document.getElementById("rec-supplier").value = "";
        showToast(res.message);
        await loadDashboard();
      } catch (err) {
        errBox.textContent = err.message;
        errBox.classList.remove("hidden");
      }
    });

    // Submit sale
    document.getElementById("form-sale").addEventListener("submit", async (e) => {
      e.preventDefault();
      const errBox = document.getElementById("sale-error");
      errBox.classList.add("hidden");
      try {
        const res = await apiFetch("/api/sales", {
          method: "POST",
          body: JSON.stringify({
            marketplace_id: Number(document.getElementById("sale-mp").value),
            product_id: Number(document.getElementById("sale-product").value),
            sale_date: document.getElementById("sale-date").value,
            quantity: Number(document.getElementById("sale-qty").value),
            unit_price: Number(document.getElementById("sale-price").value),
            commission: Number(document.getElementById("sale-commission").value || 0),
            logistics: Number(document.getElementById("sale-logistics").value || 0),
            ads: Number(document.getElementById("sale-ads").value || 0),
          }),
        });
        closeModal("modal-sale");
        showToast(res.message);
        await loadDashboard();
      } catch (err) {
        errBox.textContent = err.message;
        errBox.classList.remove("hidden");
      }
    });

    // Sale live hints
    ["sale-product", "sale-qty", "sale-price", "sale-commission", "sale-logistics", "sale-ads"].forEach((id) => {
      document.getElementById(id).addEventListener("input", updateSaleHint);
      document.getElementById(id).addEventListener("change", updateSaleHint);
    });

    // Reset demo
    document.getElementById("btn-reset-demo").addEventListener("click", async () => {
      if (!confirm("Сбросить базу к эталонным данным из тестового задания? Все добавленные вручную записи будут удалены.")) return;
      try {
        const res = await apiFetch("/api/demo/reset", { method: "POST" });
        state.expandedSales.clear();
        document.getElementById("date-from").value = "";
        document.getElementById("date-to").value = "";
        document.querySelectorAll(".preset-chip[data-from]").forEach((c) => {
          c.classList.toggle("active", c.dataset.from === "" && c.dataset.to === "");
        });
        await loadCatalogs();
        await loadDashboard();
        showToast(res.message);
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    // Copy SQL
    document.getElementById("btn-copy-sql").addEventListener("click", async () => {
      const txt = document.getElementById("sql-preview").textContent;
      try {
        await navigator.clipboard.writeText(txt);
        showToast("SQL-запрос скопирован в буфер обмена");
      } catch {
        showToast("Не удалось скопировать автоматически", "error");
      }
    });
  }

  async function init() {
    bindEvents();
    await loadCatalogs();
    await loadDashboard();
  }

  init();
})();
