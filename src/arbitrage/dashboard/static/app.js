"use strict";

const state = {
  summary: null,
  config: null,
  opportunities: null,
  business: null,
  view: "overview",
};

const moneyFormatter = new Intl.NumberFormat("it-IT", {
  style: "currency",
  currency: "EUR",
});
const numberFormatter = new Intl.NumberFormat("it-IT");
const compactFormatter = new Intl.NumberFormat("it-IT", {
  notation: "compact",
  maximumFractionDigits: 1,
});
const dateTimeFormatter = new Intl.DateTimeFormat("it-IT", {
  dateStyle: "short",
  timeStyle: "short",
});
const monthFormatter = new Intl.DateTimeFormat("it-IT", {
  month: "short",
  year: "2-digit",
});
const escapeMap = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

const el = (id) => document.getElementById(id);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => escapeMap[char]);

function money(value) {
  if (value === null || value === undefined || value === "") return "—";
  const parsed = Number(value);
  return Number.isFinite(parsed) ? moneyFormatter.format(parsed) : "—";
}

function number(value) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? numberFormatter.format(parsed) : "—";
}

function ratio(value) {
  if (value === null || value === undefined || value === "") return "—";
  const parsed = Number(value);
  return Number.isFinite(parsed) ? `${(parsed * 100).toFixed(1)}%` : "—";
}

function percentNumber(value) {
  if (value === null || value === undefined || value === "") return "—";
  const parsed = Number(value);
  return Number.isFinite(parsed) ? `${parsed.toFixed(1)}%` : "—";
}

function dateTime(value) {
  if (!value) return "—";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return String(value);
  return dateTimeFormatter.format(parsed);
}

function monthLabel(value) {
  const parsed = new Date(`${value}-01T00:00:00Z`);
  return Number.isNaN(parsed.getTime()) ? String(value) : monthFormatter.format(parsed);
}

function fileSize(bytes) {
  if (bytes === null || bytes === undefined) return "—";
  const value = Number(bytes);
  if (!Number.isFinite(value)) return "—";
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

function safeUrl(value) {
  try {
    const parsed = new URL(String(value), window.location.origin);
    return ["http:", "https:"].includes(parsed.protocol) ? parsed.href : null;
  } catch {
    return null;
  }
}

function link(value, label) {
  const target = safeUrl(value);
  return target
    ? `<a href="${esc(target)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>`
    : esc(label);
}

function td(value, className = "") {
  return `<td class="${className}">${value}</td>`;
}

function badge(value, extra = "") {
  return `<span class="badge ${extra}">${esc(value)}</span>`;
}

let toastTimer = null;
function toast(message, kind = "ok") {
  const node = el("toast");
  node.textContent = message;
  node.className = `toast ${kind}`;
  node.hidden = false;
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    node.hidden = true;
  }, 6500);
}

function setConnection(ok, text) {
  const node = el("connection");
  node.className = `pill ${ok ? "ok" : "error"}`;
  node.textContent = text;
}

async function api(path, options = {}) {
  const settings = {
    method: options.method || "GET",
    headers: { Accept: "application/json" },
  };
  if (options.body !== undefined) {
    settings.body = JSON.stringify(options.body);
    settings.headers["Content-Type"] = "application/json";
  }
  const response = await fetch(path, settings);
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.error || `Errore HTTP ${response.status}`);
  }
  return payload;
}

function showView(name) {
  state.view = name;
  document.querySelectorAll(".tab").forEach((button) => {
    button.classList.toggle("active", button.dataset.view === name);
  });
  document.querySelectorAll(".view").forEach((section) => {
    section.classList.toggle("active", section.id === `view-${name}`);
  });
  if (name === "opportunities") loadOpportunities();
  if (name === "valuations") loadValuations();
  if (name === "scan") loadScan();
  if (name === "business") loadBusiness();
  if (name === "config") loadConfig();
  if (name === "data") loadData();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function marketOptions(includeGlobal) {
  const markets = state.summary?.markets || [];
  const prefix = includeGlobal ? '<option value="">Globale</option>' : "";
  return (
    prefix +
    markets
      .map(
        (market) =>
          `<option value="${esc(market.name)}">${esc(market.label)}${
            market.enabled ? "" : " (disabilitato)"
          }</option>`,
      )
      .join("")
  );
}

function populateMarketSelects() {
  const opportunity = el("opportunityMarket");
  const previousOpportunity = opportunity.value;
  opportunity.innerHTML = marketOptions(false);
  if ([...opportunity.options].some((option) => option.value === previousOpportunity)) {
    opportunity.value = previousOpportunity;
  }
  if (!opportunity.value && state.summary) {
    opportunity.value = state.summary.default_market;
  }

  const valuation = el("valuationMarket");
  const previousValuation = valuation.value;
  valuation.innerHTML = marketOptions(false);
  if ([...valuation.options].some((option) => option.value === previousValuation)) {
    valuation.value = previousValuation;
  }
  if (!valuation.value && state.summary) {
    valuation.value = state.summary.default_market;
  }

  const business = el("businessMarket");
  const previousBusiness = business.value;
  business.innerHTML = marketOptions(true);
  if ([...business.options].some((option) => option.value === previousBusiness)) {
    business.value = previousBusiness;
  }

  const scan = el("scanMarket");
  const previousScan = scan.value;
  scan.innerHTML = marketOptions(false);
  if ([...scan.options].some((option) => option.value === previousScan)) {
    scan.value = previousScan;
  }
  if (!scan.value && state.summary) {
    scan.value = state.summary.default_market;
  }
}

async function loadSummary() {
  const [summary, config] = await Promise.all([api("/api/summary"), api("/api/config")]);
  state.summary = summary;
  state.config = config;
  populateMarketSelects();
  renderSummary();
  renderConfig();
  setConnection(true, "connessa");
}

function renderSummary() {
  const summary = state.summary;
  if (!summary) return;
  el("generated").textContent = `Aggiornato ${dateTime(summary.generated_at)}`;
  const present = summary.markets.filter((market) => market.database.exists).length;
  el("subtitle").textContent = `${present}/${summary.markets.length} database di mercato · ${
    summary.business.database.exists ? "registro economico presente" : "registro economico assente"
  }`;
  el("marketCards").innerHTML = summary.markets.map(renderMarketCard).join("");
  renderWarnings(summary.warnings);
  renderBusinessSnapshot(summary.business);
  el("footerConfig").textContent = summary.config_path
    ? `config: ${summary.config_path}`
    : "configurazione predefinita";
  loadTopOpportunities();
}

function renderMarketCard(market) {
  if (!market.database.exists) {
    return `<article class="card ${market.enabled ? "" : "disabled"}">
      <div class="panel-head">
        <div><div class="label">${esc(market.label)}</div><div class="value">—</div></div>
        ${badge(market.currency)}
      </div>
      <div class="meta">Database assente</div>
      <div class="meta"><code>${esc(market.database.path)}</code></div>
      <div class="meta">Soglia ${money(market.thresholds.min_buyback_price)} · margine ${money(
        market.thresholds.min_gross_margin,
      )}</div>
    </article>`;
  }
  const activity = market.activity || {};
  const summary = market.summary || {};
  const offers = Number(summary.by_status?.offer || 0);
  const listings = Number(summary.listings || 0);
  const opportunities = Number(summary.opportunities || 0);
  const distribution = Object.entries(activity.listings_by_marketplace || {});
  const max = Math.max(1, ...distribution.map(([, count]) => Number(count)));
  const bars = distribution
    .map(([name, count]) => {
      const normalized = name.toLowerCase();
      const className =
        normalized === "ebay" ? "bar-ebay" : normalized === "vinted" ? "bar-vinted" : "bar-other";
      const width = ((Number(count) / max) * 100).toFixed(1);
      return `<span class="${className}" style="width:${width}%" title="${esc(name)}: ${number(
        count,
      )}"></span>`;
    })
    .join("");
  const top = activity.top_opportunity;
  return `<article class="card ${market.enabled ? "" : "disabled"}">
    <div class="panel-head">
      <div><div class="label">${esc(market.label)}</div><div class="value">${number(
        offers,
      )} offerte</div></div>
      ${badge(market.currency)}
    </div>
    <div class="meta">${number(summary.valuations || 0)} valutazioni · ${number(
      listings,
    )} annunci · ${number(opportunities)} occasioni</div>
    ${
      Number(summary.harvest_candidates || 0) > 0
        ? `<div class="meta">${number(summary.harvest_candidates)} candidati acquisiti</div>`
        : ""
    }
    <div class="bar">${bars}</div>
    <div class="meta">Ultima valutazione: ${dateTime(activity.last_valuation_at)}</div>
    <div class="meta">Ultimo annuncio: ${dateTime(activity.last_listing_at)}</div>
    <div class="meta">Soglia ${money(market.thresholds.min_buyback_price)} · margine min ${money(
      market.thresholds.min_gross_margin,
    )}</div>
    ${
      top
        ? `<div class="meta">Migliore: ${esc(top.title || top.identifier)} · ${money(
            top.net_margin,
          )}</div>`
        : ""
    }
  </article>`;
}

function renderWarnings(warnings) {
  const panel = el("warningsPanel");
  const list = el("warningsList");
  if (!warnings || warnings.length === 0) {
    panel.hidden = true;
    list.innerHTML = "";
    return;
  }
  panel.hidden = false;
  list.innerHTML = warnings.map((warning) => `<li>${esc(warning)}</li>`).join("");
}

function renderBusinessSnapshot(business) {
  const container = el("businessSnapshot");
  if (!business || !business.database.exists) {
    container.className = "stack empty";
    container.textContent = business
      ? `Nessun registro: ${business.database.path}`
      : "Registro economico non disponibile.";
    return;
  }
  const summary = business.summary || {};
  const activity = business.activity || {};
  const databases = business.databases || [];
  container.className = "stack";
  container.innerHTML = `<div class="cards kpis">
    ${kpi("Vendite", number(summary.sales), `${number(summary.uncosted_sales)} senza costo`)}
    ${kpi("Incasso netto", money(summary.net_receipts))}
    ${kpi(
      "Utile netto",
      money(summary.net_profit),
      "",
      Number(summary.net_profit) >= 0 ? "positive" : "negative",
    )}
    ${kpi("ROI", ratio(summary.roi))}
  </div>
  <div class="kv">
    <dt>Registri</dt><dd>${databases.length ? number(databases.length) : "1"}</dd>
    <dt>Ultima vendita</dt><dd>${dateTime(activity.last_sale_on)}</dd>
    <dt>Ultimo acquisto</dt><dd>${dateTime(activity.last_purchase_on)}</dd>
    <dt>Canali</dt><dd>${esc((activity.channels || []).join(", ") || "nessuno")}</dd>
  </div>`;
}

function kpi(label, value, meta = "", className = "") {
  return `<article class="card">
    <div class="label">${esc(label)}</div>
    <div class="value ${className}">${value}</div>
    ${meta ? `<div class="meta">${meta}</div>` : ""}
  </article>`;
}

async function loadTopOpportunities() {
  const container = el("topOpportunities");
  try {
    const market = state.summary?.default_market || "books";
    const data = await api(
      `/api/opportunities?market=${encodeURIComponent(market)}&limit=5`,
    );
    if (!data.exists) {
      container.className = "stack empty";
      container.textContent = data.warning || "Nessun database di mercato.";
      return;
    }
    if (!data.records.length) {
      container.className = "stack empty";
      container.textContent = "Nessuna occasione registrata.";
      return;
    }
    container.className = "table-wrap";
    container.innerHTML = `<table>
      <thead><tr><th>ISBN</th><th>Titolo</th><th>Canale</th><th class="num">Netto</th></tr></thead>
      <tbody>${data.records
        .map(
          (record) => `<tr>
            ${td(esc(record.identifier))}
            ${td(link(record.url, record.title || record.identifier))}
            ${td(badge(record.marketplace))}
            ${td(money(record.net_margin), "num")}
          </tr>`,
        )
        .join("")}</tbody>
    </table>`;
  } catch (error) {
    container.className = "stack empty";
    container.textContent = error.message;
  }
}

async function loadOpportunities() {
  const market = el("opportunityMarket").value;
  const marketplace = el("opportunityMarketplace").value;
  const minMargin = el("opportunityMargin").value;
  const limit = el("opportunityLimit").value || "100";
  const params = new URLSearchParams({ market, limit });
  if (marketplace) params.set("marketplace", marketplace);
  if (minMargin) params.set("min_margin", minMargin);
  try {
    const data = await api(`/api/opportunities?${params}`);
    state.opportunities = data;
    const select = el("opportunityMarketplace");
    const previous = select.value;
    select.innerHTML =
      '<option value="">Tutti</option>' +
      data.marketplaces
        .map((name) => `<option value="${esc(name)}">${esc(name)}</option>`)
        .join("");
    if ([...select.options].some((option) => option.value === previous)) {
      select.value = previous;
    }
    renderOpportunities(data);
  } catch (error) {
    el("opportunitiesTable").className = "table-wrap empty";
    el("opportunitiesTable").textContent = error.message;
    toast(error.message, "error");
  }
}

function renderOpportunities(data) {
  const container = el("opportunitiesTable");
  el("opportunityCount").textContent = data.warning
    ? data.warning
    : `${number(data.total)} occasioni con i filtri correnti · ${number(
        data.records.length,
      )} mostrate`;
  if (!data.records.length) {
    container.className = "table-wrap empty";
    container.textContent = data.warning || "Nessuna occasione con questi filtri.";
    return;
  }
  container.className = "table-wrap";
  container.innerHTML = `<table>
    <thead><tr>
      <th>ISBN</th><th>Titolo</th><th>Canale</th>
      <th class="num">Acquisto</th><th class="num">Riacquisto</th>
      <th class="num">Lordo</th><th class="num">Netto</th><th class="num">Rapporto</th>
    </tr></thead>
    <tbody>${data.records
      .map(
        (record) => `<tr>
          ${td(esc(record.identifier))}
          ${td(link(record.url, record.title || "(titolo assente)"))}
          ${td(badge(record.marketplace))}
          ${td(money(record.buy_price), "num")}
          ${td(money(record.buyback_price), "num")}
          ${td(money(record.gross_margin), "num")}
          ${td(money(record.net_margin), "num")}
          ${td(record.ratio === null ? "—" : Number(record.ratio).toFixed(2), "num")}
        </tr>`,
      )
      .join("")}</tbody>
  </table>`;
}

const VALUATION_STATUS_LABELS = {
  offer: "Con offerta",
  no_offer: "Senza offerta",
  error: "Errore",
};

async function loadValuations() {
  const market = el("valuationMarket").value;
  const status = el("valuationStatus").value;
  const limit = el("valuationLimit").value || "500";
  const params = new URLSearchParams({ market, limit });
  if (status) params.set("status", status);
  try {
    const data = await api(`/api/valuations?${params}`);
    renderValuations(data);
  } catch (error) {
    el("valuationsTable").className = "table-wrap empty";
    el("valuationsTable").textContent = error.message;
    toast(error.message, "error");
  }
}

function renderValuations(data) {
  const container = el("valuationsTable");
  const statuses = Object.entries(data.statuses || {})
    .map(([name, count]) => `${VALUATION_STATUS_LABELS[name] || name}: ${number(count)}`)
    .join(" · ");
  el("valuationCount").textContent = data.warning
    ? data.warning
    : `${number(data.total)} valutazioni con i filtri correnti · ${number(
        data.records.length,
      )} mostrate${statuses ? ` · ${statuses}` : ""}`;
  if (!data.records.length) {
    container.className = "table-wrap empty";
    container.textContent = data.warning || "Nessuna valutazione con questi filtri.";
    return;
  }
  container.className = "table-wrap";
  container.innerHTML = `<table>
    <thead><tr>
      <th>EAN/ISBN</th><th>Titolo</th><th>Tipo</th><th>Stato</th>
      <th class="num">Offerta</th><th class="num">Domanda</th><th class="num">Controllato</th>
    </tr></thead>
    <tbody>${data.records
      .map(
        (record) => `<tr>
          ${td(esc(record.identifier))}
          ${td(esc(record.title || record.error || "—"))}
          ${td(esc(record.item_type || "—"))}
          ${td(badge(VALUATION_STATUS_LABELS[record.status] || record.status))}
          ${td(record.price === null ? "—" : money(record.price), "num")}
          ${td(record.demand_rating === null ? "—" : number(record.demand_rating), "num")}
          ${td(dateTime(record.checked_at), "num")}
        </tr>`,
      )
      .join("")}</tbody>
  </table>`;
}

async function loadBusiness() {
  const market = el("businessMarket").value;
  const channel = el("businessChannel").value;
  const params = new URLSearchParams();
  if (market) params.set("market", market);
  if (channel) params.set("channel", channel);
  try {
    const query = params.toString();
    const data = await api(`/api/business${query ? `?${query}` : ""}`);
    state.business = data;
    const select = el("businessChannel");
    const previous = select.value;
    select.innerHTML =
      '<option value="">Tutti</option>' +
      (data.channels || [])
        .map((name) => `<option value="${esc(name)}">${esc(name || "(non indicato)")}</option>`)
        .join("");
    if ([...select.options].some((option) => option.value === previous)) {
      select.value = previous;
    }
    renderBusiness(data);
  } catch (error) {
    el("businessKpis").innerHTML = "";
    toast(error.message, "error");
  }
}

function renderBusiness(data) {
  const container = el("businessKpis");
  if (!data.exists) {
    container.innerHTML = `<article class="card"><div class="meta">${esc(
      data.warning || "Registro non disponibile.",
    )}</div></article>`;
    el("salesTable").className = "table-wrap empty";
    el("salesTable").textContent = "Nessuna vendita.";
    el("purchasesTable").className = "table-wrap empty";
    el("purchasesTable").textContent = "Nessun acquisto.";
    el("expensesTable").className = "table-wrap empty";
    el("expensesTable").textContent = "Nessuna spesa.";
    drawSalesChart(el("salesChart"), []);
    drawRoiChart(el("roiChart"), []);
    return;
  }
  const report = data.report || {};
  container.innerHTML = [
    kpi("Vendite", number(report.sales_count), `${number(report.uncosted_sales)} senza costo`),
    kpi("Incasso lordo", money(report.gross_receipts)),
    kpi("Incasso netto", money(report.net_receipts)),
    kpi("COGS", money(report.cost_of_goods)),
    kpi("Margine", money(report.margin)),
    kpi("Spese operative", money(report.operating_expenses)),
    kpi(
      "Utile netto",
      money(report.net_profit),
      "",
      Number(report.net_profit) >= 0 ? "positive" : "negative",
    ),
    kpi("ROI", ratio(report.roi), `margine ${ratio(report.margin_percent)}`),
  ].join("");

  renderSales(data.sales || []);
  renderPurchases(data.purchases || []);
  renderExpenses(data.expenses || []);
  requestAnimationFrame(() => {
    drawSalesChart(el("salesChart"), data.series || []);
    drawRoiChart(el("roiChart"), data.series || []);
  });
}

function renderSales(sales) {
  const container = el("salesTable");
  el("salesCount").textContent = `${number(sales.length)} movimenti`;
  if (!sales.length) {
    container.className = "table-wrap empty";
    container.textContent = "Nessuna vendita.";
    return;
  }
  container.className = "table-wrap";
  container.innerHTML = `<table>
    <thead><tr>
      <th>Data</th><th>Titolo</th><th>Canale</th><th>Stato</th>
      <th class="num">Lordo</th><th class="num">Netto</th>
      <th class="num">Costo</th><th class="num">Utile</th>
    </tr></thead>
    <tbody>${sales
      .map((sale) => {
        const economics = sale.economics || {};
        const profit = economics.cost_known
          ? money(economics.profit)
          : '<span class="subtle">n.d.</span>';
        const profitClass = economics.cost_known
          ? Number(economics.profit) >= 0
            ? "positive"
            : "negative"
          : "";
        return `<tr>
          ${td(esc(sale.sold_on))}
          ${td(esc(sale.title || "(senza titolo)"))}
          ${td(badge(sale.channel || "non indicato"))}
          ${td(esc(sale.status))}
          ${td(money(economics.gross_receipts), "num")}
          ${td(money(economics.net_receipts), "num")}
          ${td(economics.cost_known ? money(economics.cost_of_goods) : "—", "num")}
          ${td(profit, `num ${profitClass}`)}
        </tr>`;
      })
      .join("")}</tbody>
  </table>`;
}

function renderPurchases(purchases) {
  const container = el("purchasesTable");
  el("purchasesCount").textContent = `${number(purchases.length)} movimenti`;
  if (!purchases.length) {
    container.className = "table-wrap empty";
    container.textContent = "Nessun acquisto.";
    return;
  }
  container.className = "table-wrap";
  container.innerHTML = `<table>
    <thead><tr>
      <th>Data</th><th>Titolo</th><th>Mercato</th>
      <th class="num">Quantità</th><th class="num">Costo unitario</th>
      <th class="num">Costo totale</th><th class="num">Venduti</th>
    </tr></thead>
    <tbody>${purchases
      .map((purchase) => {
        const total =
          Number(purchase.unit_cost) * Number(purchase.quantity) +
          Number(purchase.shipping_cost) +
          Number(purchase.other_cost);
        return `<tr>
          ${td(esc(purchase.purchased_on))}
          ${td(esc(purchase.title || "(senza titolo)"))}
          ${td(badge(purchase.marketplace || purchase.market))}
          ${td(number(purchase.quantity), "num")}
          ${td(money(purchase.unit_cost), "num")}
          ${td(money(total), "num")}
          ${td(`${number(purchase.sold_quantity)}/${number(purchase.quantity)}`, "num")}
        </tr>`;
      })
      .join("")}</tbody>
  </table>`;
}

function renderExpenses(expenses) {
  const container = el("expensesTable");
  el("expensesCount").textContent = `${number(expenses.length)} movimenti`;
  if (!expenses.length) {
    container.className = "table-wrap empty";
    container.textContent = "Nessuna spesa.";
    return;
  }
  container.className = "table-wrap";
  container.innerHTML = `<table>
    <thead><tr>
      <th>Data</th><th>Categoria</th><th>Descrizione</th><th>Mercato</th>
      <th class="num">Importo</th>
    </tr></thead>
    <tbody>${expenses
      .map(
        (expense) => `<tr>
          ${td(esc(expense.spent_on))}
          ${td(esc(expense.category))}
          ${td(esc(expense.description || "—"))}
          ${td(badge(expense.market || "globale"))}
          ${td(money(expense.amount), "num")}
        </tr>`,
      )
      .join("")}</tbody>
  </table>`;
}

function prepareCanvas(canvas) {
  const rect = canvas.getBoundingClientRect();
  const width = Math.max(320, Math.round(rect.width || canvas.clientWidth || 640));
  const height = Math.max(180, Math.round(rect.height || canvas.clientHeight || 220));
  const devicePixelRatio = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * devicePixelRatio);
  canvas.height = Math.round(height * devicePixelRatio);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
  ctx.clearRect(0, 0, width, height);
  return { ctx, width, height };
}

function drawEmpty(ctx, width, height, message) {
  ctx.fillStyle = "#9aa7b4";
  ctx.font = "13px system-ui, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(message, width / 2, height / 2);
}

function yAxis(ctx, min, max, top, plotHeight, width, left, formatter) {
  ctx.font = "11px system-ui, sans-serif";
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  ctx.strokeStyle = "#2b3542";
  ctx.fillStyle = "#9aa7b4";
  ctx.lineWidth = 1;
  const steps = 4;
  for (let index = 0; index <= steps; index += 1) {
    const value = max - ((max - min) * index) / steps;
    const y = top + (plotHeight * index) / steps;
    ctx.beginPath();
    ctx.moveTo(left, y);
    ctx.lineTo(width - 12, y);
    ctx.stroke();
    ctx.fillText(formatter(value), left - 8, y);
  }
}

function drawMonthLabels(ctx, series, left, plotWidth, top, plotHeight) {
  const step = Math.max(1, Math.ceil(series.length / 8));
  ctx.fillStyle = "#9aa7b4";
  ctx.font = "11px system-ui, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  series.forEach((item, index) => {
    if (index % step !== 0 && index !== series.length - 1) return;
    const x = left + (plotWidth * (index + 0.5)) / series.length;
    ctx.fillText(monthLabel(item.month), x, top + plotHeight + 9);
  });
}

function drawSalesChart(canvas, series) {
  const { ctx, width, height } = prepareCanvas(canvas);
  if (!series.length) {
    drawEmpty(ctx, width, height, "Nessun movimento economico da mostrare");
    return;
  }
  const values = series.flatMap((item) => [Number(item.net_receipts), Number(item.net_profit)]);
  const max = Math.max(0, ...values);
  const min = Math.min(0, ...values);
  const range = max - min || 1;
  const left = 62;
  const top = 26;
  const plotWidth = width - left - 14;
  const plotHeight = height - top - 42;
  const y = (value) => top + plotHeight * (1 - (value - min) / range);

  yAxis(ctx, min, max, top, plotHeight, width, left, (value) => `${compactFormatter.format(value)} €`);
  ctx.strokeStyle = "#4b5563";
  ctx.beginPath();
  ctx.moveTo(left, y(0));
  ctx.lineTo(width - 14, y(0));
  ctx.stroke();

  const groupWidth = plotWidth / series.length;
  const barWidth = Math.max(3, Math.min(15, groupWidth * 0.3));
  series.forEach((item, index) => {
    const center = left + groupWidth * (index + 0.5);
    const receipts = Number(item.net_receipts);
    const profit = Number(item.net_profit);
    const receiptsTop = Math.min(y(receipts), y(0));
    const receiptsHeight = Math.max(1, Math.abs(y(receipts) - y(0)));
    ctx.fillStyle = "#f0b429";
    ctx.fillRect(center - barWidth - 1.5, receiptsTop, barWidth, receiptsHeight);
    const profitTop = Math.min(y(profit), y(0));
    const profitHeight = Math.max(1, Math.abs(y(profit) - y(0)));
    ctx.fillStyle = profit >= 0 ? "#3fb950" : "#f85149";
    ctx.fillRect(center + 1.5, profitTop, barWidth, profitHeight);
  });

  drawMonthLabels(ctx, series, left, plotWidth, top, plotHeight);
  drawLegend(ctx, width, [
    { color: "#f0b429", label: "Incasso netto" },
    { color: "#3fb950", label: "Utile netto" },
  ]);
}

function drawRoiChart(canvas, series) {
  const { ctx, width, height } = prepareCanvas(canvas);
  const points = series.map((item) => {
    const roi = item.roi === null || item.roi === undefined ? null : Number(item.roi) * 100;
    const net = Number(item.net_receipts);
    const margin = Number(item.margin);
    const marginPercent = net !== 0 ? (margin / net) * 100 : null;
    return { roi, marginPercent };
  });
  const values = points.flatMap((point) =>
    [point.roi, point.marginPercent].filter((value) => value !== null),
  );
  if (!values.length) {
    drawEmpty(ctx, width, height, "Nessun dato di margine o ROI");
    return;
  }
  const max = Math.max(0, ...values);
  const min = Math.min(0, ...values);
  const range = max - min || 1;
  const left = 62;
  const top = 26;
  const plotWidth = width - left - 14;
  const plotHeight = height - top - 42;
  const y = (value) => top + plotHeight * (1 - (value - min) / range);

  yAxis(ctx, min, max, top, plotHeight, width, left, (value) => `${value.toFixed(0)}%`);
  ctx.strokeStyle = "#4b5563";
  ctx.beginPath();
  ctx.moveTo(left, y(0));
  ctx.lineTo(width - 14, y(0));
  ctx.stroke();

  const drawLine = (key, color) => {
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = 2;
    let started = false;
    ctx.beginPath();
    points.forEach((point, index) => {
      const value = point[key];
      if (value === null) {
        started = false;
        return;
      }
      const x = left + (plotWidth * (index + 0.5)) / series.length;
      const pointY = y(value);
      if (!started) {
        ctx.moveTo(x, pointY);
        started = true;
      } else {
        ctx.lineTo(x, pointY);
      }
      ctx.fillRect(x - 2.5, pointY - 2.5, 5, 5);
    });
    ctx.stroke();
  };
  drawLine("marginPercent", "#f0b429");
  drawLine("roi", "#58a6ff");

  drawMonthLabels(ctx, series, left, plotWidth, top, plotHeight);
  drawLegend(ctx, width, [
    { color: "#58a6ff", label: "ROI" },
    { color: "#f0b429", label: "Margine su incasso netto" },
  ]);
}

function drawLegend(ctx, width, entries) {
  ctx.font = "11px system-ui, sans-serif";
  ctx.textBaseline = "middle";
  let x = width - 14;
  entries
    .slice()
    .reverse()
    .forEach((entry) => {
      ctx.textAlign = "right";
      ctx.fillStyle = "#9aa7b4";
      ctx.fillText(entry.label, x, 12);
      const textWidth = ctx.measureText(entry.label).width;
      ctx.fillStyle = entry.color;
      ctx.fillRect(x - textWidth - 12, 8, 7, 7);
      x -= textWidth + 24;
    });
}

let scanPollTimer = null;

async function loadScan() {
  await refreshScanStatus();
  await loadCandidateFiles();
}

async function refreshScanStatus() {
  try {
    const data = await api("/api/scan/status");
    renderScanStatus(data);
  } catch (error) {
    toast(error.message, "error");
  }
}

function renderScanStatus(data) {
  const statusText = el("scanStatusText");
  const progress = el("scanProgress");
  statusText.textContent = data.status;
  const lines = (data.progress || []).join("\n");
  progress.textContent = lines || "Nessun output.";
  progress.className = lines ? "" : "empty";
  const resultBox = el("scanResult");
  const resultContent = el("scanResultContent");
  if (data.status === "completed" && data.result) {
    resultBox.hidden = false;
    const result = data.result;
    const counts = result.counts || {};
    const extra =
      result.pipeline === "media"
        ? `<dt>Riusati</dt><dd>${number(counts.reused)}</dd>
           <dt>Tipo non consentito</dt><dd>${number(counts.wrong_item_type)}</dd>
           <dt>Tipo sconosciuto</dt><dd>${number(counts.unknown_item_type)}</dd>
           <dt>Sotto soglia</dt><dd>${number(counts.below_threshold)}</dd>`
        : "";
    resultContent.innerHTML = `<div class="kv">
      <dt>Mercato</dt><dd>${esc(result.market)}</dd>
      <dt>Pipeline</dt><dd>${esc(result.pipeline || "books")}</dd>
      <dt>Database</dt><dd><code>${esc(result.database)}</code></dd>
      <dt>Candidati</dt><dd>${number(counts.candidates)}</dd>
      <dt>Offerte</dt><dd>${number(counts.offers)}</dd>
      <dt>Senza offerta</dt><dd>${number(counts.no_offers)}</dd>
      <dt>Errori</dt><dd>${number(counts.errors)}</dd>
      ${extra}
      <dt>Annunci</dt><dd>${number(counts.listings)}</dd>
      <dt>Occasioni</dt><dd>${number(counts.opportunities)}</dd>
      <dt>Export</dt><dd>${number(Object.keys(result.exports || {}).length)} file</dd>
    </div>`;
  } else if (data.status === "failed") {
    resultBox.hidden = false;
    resultContent.innerHTML = `<p class="negative">${esc(data.error || "Scan fallito.")}</p>`;
  } else {
    resultBox.hidden = true;
  }
  const button = el("scanStart");
  button.disabled = data.status === "running";
  button.textContent = data.status === "running" ? "Scan in corso…" : "Avvia scan";
  el("scanCancel").disabled = data.status !== "running";

  if (data.status === "running") {
    if (!scanPollTimer) {
      scanPollTimer = setInterval(refreshScanStatus, 2000);
    }
  } else {
    if (scanPollTimer) {
      clearInterval(scanPollTimer);
      scanPollTimer = null;
    }
  }
}

async function startScan(event) {
  event.preventDefault();
  const scrapers = [];
  if (el("scanEbay").checked) scrapers.push("ebay");
  if (el("scanVinted").checked) scrapers.push("vinted");
  const body = {
    market: el("scanMarket").value,
    input: el("scanInput").value,
    options: {
      reevaluate: el("scanReevaluate").checked,
      retry_errors: el("scanRetryErrors").checked,
      force: el("scanForce").checked,
      no_export: el("scanNoExport").checked,
      limit: Number(el("scanLimit").value) || 200,
      min_price: el("scanMinPrice").value || null,
      scrapers: scrapers.length ? scrapers : null,
    },
  };
  try {
    await api("/api/scan", { method: "POST", body });
    toast("Scan avviato.");
    await refreshScanStatus();
  } catch (error) {
    toast(error.message, "error");
  }
}

async function loadCandidateFiles() {
  try {
    const market = el("scanMarket").value;
    const query = market ? `?market=${encodeURIComponent(market)}` : "";
    const data = await api(`/api/candidates${query}`);
    const select = el("candidateFile");
    const previous = select.value;
    select.innerHTML = (data.files || [])
      .map((file) => `<option value="${esc(file.name)}">${esc(file.name)} (${fileSize(file.size_bytes)})</option>`)
      .join("");
    if (!select.options.length) {
      select.innerHTML = '<option value="">Nessun file</option>';
    }
    if ([...select.options].some((option) => option.value === previous)) {
      select.value = previous;
    }
    el("candidateInfo").textContent = data.files.length
      ? `${number(data.files.length)} file disponibili.`
      : `Nessun file candidati trovato in ${(data.directories || []).join(", ") || "data/candidates"}.`;
  } catch (error) {
    toast(error.message, "error");
  }
}

async function loadCandidateIntoInput() {
  const name = el("candidateFile").value;
  if (!name) {
    toast("Seleziona un file.", "error");
    return;
  }
  try {
    const body = { name, market: el("scanMarket").value || null };
    const data = await api("/api/candidates/load", { method: "POST", body });
    el("scanInput").value = data.content || "";
    toast(`Caricati ${number((data.content || "").split(/\n/).filter(Boolean).length)} codici.`);
  } catch (error) {
    toast(error.message, "error");
  }
}

function loadConfig() {
  renderConfig();
}

function renderConfig() {
  const config = state.config;
  const container = el("configContent");
  if (!config) {
    container.className = "grid two empty";
    container.textContent = "Nessuna configurazione caricata.";
    return;
  }
  container.className = "grid two";
  const general = config.general || {};
  const markets = Object.entries(config.markets || {});
  const integrations = config.integrations || {};
  const paths = config.paths || {};
  const credentials = config.credentials || {};

  const marketPanels = markets
    .map(([name, market]) => {
      const estimates = market.estimates || {};
      return `<article class="panel">
        <div class="panel-head"><h3>${esc(market.label || name)}</h3>${badge(
          market.enabled ? "abilitato" : "disabilitato",
        )}</div>
        <dl class="kv">
          <dt>Chiave</dt><dd>${esc(name)}</dd>
          <dt>Pipeline</dt><dd>${badge(market.pipeline || "books")}</dd>
          <dt>Database</dt><dd><code>${esc(market.database)}</code></dd>
          <dt>Registro economico</dt><dd><code>${esc(market.business_database || "globale")}</code></dd>
          <dt>Valuta</dt><dd>${esc(market.currency)}</dd>
          <dt>Soglia riacquisto</dt><dd>${money(market.min_buyback_price)}</dd>
          <dt>Margine lordo minimo</dt><dd>${money(market.min_gross_margin)}</dd>
          <dt>Spedizione entrata</dt><dd>${money(estimates.inbound_shipping)}</dd>
          <dt>Spedizione uscita</dt><dd>${money(estimates.outbound_shipping)}</dd>
          <dt>Commissione</dt><dd>${percentNumber(estimates.marketplace_fee_percent)}</dd>
          <dt>Packaging</dt><dd>${money(estimates.packaging)}</dd>
        </dl>
      </article>`;
    })
    .join("");

  const integrationPanels = Object.entries(integrations)
    .map(([name, integration]) => {
      const details = Object.entries(integration)
        .map(([key, value]) => {
          if (typeof value === "boolean") {
            return `<dt>${esc(key)}</dt><dd>${value ? "sì" : "no"}</dd>`;
          }
          return `<dt>${esc(key)}</dt><dd><code>${esc(value)}</code></dd>`;
        })
        .join("");
      return `<article class="panel">
        <div class="panel-head"><h3>${esc(name)}</h3>${badge(
          integration.enabled ? "abilitata" : "disabilitata",
        )}</div>
        <dl class="kv">${details}</dl>
      </article>`;
    })
    .join("");

  const credentialItems = Object.entries(credentials)
    .map(
      ([name, present]) =>
        `<dt>${esc(name)}</dt><dd><span class="pill ${
          present ? "ok" : "error"
        }">${present ? "presente" : "assente"}</span></dd>`,
    )
    .join("");

  const pathItems = Object.entries(paths)
    .map(([name, value]) => `<dt>${esc(name)}</dt><dd><code>${esc(value)}</code></dd>`)
    .join("");

  container.innerHTML = `
    <article class="panel">
      <div class="panel-head"><h3>Generale</h3>${badge("sola lettura")}</div>
      <dl class="kv">
        <dt>File di configurazione</dt><dd><code>${esc(
          config.config_path || "(predefinito)",
        )}</code></dd>
        <dt>Valuta</dt><dd>${esc(general.currency)}</dd>
        <dt>Fuso orario</dt><dd>${esc(general.timezone)}</dd>
        <dt>Mercato predefinito</dt><dd>${esc(general.default_market)}</dd>
      </dl>
      <p class="subtle small" style="margin-top:0.8rem">
        Le modifiche si fanno nel file TOML e richiedono il riavvio della dashboard.
      </p>
    </article>
    <article class="panel">
      <div class="panel-head"><h3>Credenziali</h3>${badge("solo presenza")}</div>
      <dl class="kv">${credentialItems}</dl>
      <p class="subtle small" style="margin-top:0.8rem">
        I valori non vengono mai letti, stampati né salvati dalla dashboard.
      </p>
    </article>
    <article class="panel">
      <div class="panel-head"><h3>Percorsi</h3></div>
      <dl class="kv">${pathItems}</dl>
    </article>
    ${marketPanels}
    ${integrationPanels}
  `;
}

async function loadData() {
  try {
    const [exports, backups] = await Promise.all([api("/api/exports"), api("/api/backups")]);
    renderExports(exports);
    renderBackups(backups);
  } catch (error) {
    toast(error.message, "error");
  }
}

function renderExports(exports) {
  const actions = el("exportActions");
  const markets = state.summary?.markets || [];
  actions.innerHTML =
    markets
      .map(
        (market) => `<button class="button secondary" type="button" data-export="${esc(
          market.name,
        )}" ${market.database.exists ? "" : "disabled"}>Export ${esc(market.label)}</button>`,
      )
      .join("") || '<span class="subtle small">Nessun mercato configurato.</span>';

  const container = el("exportsList");
  if (!exports.exists || !exports.markets.length) {
    container.className = "stack empty";
    container.textContent = `Nessun export in ${exports.directory}.`;
    return;
  }
  container.className = "stack";
  container.innerHTML = exports.markets
    .map(
      (market) => `<div>
        <div class="panel-head">
          <strong>${esc(market.market)}</strong>
          <span class="subtle small">${number(market.file_count)} file · ${dateTime(
            market.latest,
          )}</span>
        </div>
        <div class="subtle small"><code>${esc(market.directory)}</code></div>
        ${
          market.files.length
            ? `<div class="table-wrap" style="margin-top:0.5rem"><table>
                <thead><tr><th>File</th><th class="num">Dimensione</th><th class="num">Modificato</th></tr></thead>
                <tbody>${market.files
                  .map(
                    (file) => `<tr>
                      ${td(esc(file.name))}
                      ${td(fileSize(file.size_bytes), "num")}
                      ${td(dateTime(file.modified_at), "num")}
                    </tr>`,
                  )
                  .join("")}</tbody>
              </table></div>`
            : ""
        }
      </div>`,
    )
    .join("");
}

function renderBackups(backups) {
  el("backupDirectory").textContent = backups.directory;
  const container = el("backupsList");
  if (!backups.count) {
    container.className = "stack empty";
    container.textContent = "Nessun backup ancora creato.";
    return;
  }
  container.className = "stack";
  container.innerHTML = `<div class="table-wrap"><table>
    <thead><tr><th>File</th><th class="num">Dimensione</th><th class="num">Creato</th></tr></thead>
    <tbody>${backups.items
      .map(
        (item) => `<tr>
          ${td(esc(item.name))}
          ${td(fileSize(item.size_bytes), "num")}
          ${td(dateTime(item.modified_at), "num")}
        </tr>`,
      )
      .join("")}</tbody>
  </table></div>`;
}

async function refreshAll() {
  const button = el("refresh");
  button.disabled = true;
  button.textContent = "Aggiorno…";
  try {
    await loadSummary();
    if (state.view === "opportunities") await loadOpportunities();
    if (state.view === "valuations") await loadValuations();
    if (state.view === "business") await loadBusiness();
    if (state.view === "data") await loadData();
  } catch (error) {
    setConnection(false, "errore");
    toast(error.message, "error");
  } finally {
    button.disabled = false;
    button.textContent = "Aggiorna";
  }
}

function bindEvents() {
  document.querySelectorAll(".tab").forEach((button) => {
    button.addEventListener("click", () => showView(button.dataset.view));
  });
  document.addEventListener("click", (event) => {
    const target = event.target.closest("[data-goto]");
    if (target) showView(target.dataset.goto);
  });
  el("refresh").addEventListener("click", refreshAll);
  el("opportunityFilters").addEventListener("submit", (event) => {
    event.preventDefault();
    loadOpportunities();
  });
  el("opportunityMarket").addEventListener("change", () => {
    el("opportunityMarketplace").value = "";
    loadOpportunities();
  });
  el("opportunityMarketplace").addEventListener("change", loadOpportunities);
  el("valuationFilters").addEventListener("submit", (event) => {
    event.preventDefault();
    loadValuations();
  });
  el("valuationMarket").addEventListener("change", loadValuations);
  el("valuationStatus").addEventListener("change", loadValuations);
  el("businessFilters").addEventListener("submit", (event) => {
    event.preventDefault();
    loadBusiness();
  });
  el("scanForm").addEventListener("submit", startScan);
  el("scanCancel").addEventListener("click", async () => {
    try {
      await api("/api/scan/cancel", { method: "POST", body: {} });
      toast("Annullamento richiesto.");
    } catch (error) {
      toast(error.message, "error");
    }
  });
  el("candidateLoad").addEventListener("click", loadCandidateIntoInput);
  el("candidateUpload").addEventListener("change", (event) => {
    const file = event.target.files && event.target.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      el("scanInput").value = String(reader.result || "");
      toast(`Caricato ${file.name}.`);
    };
    reader.onerror = () => toast("Lettura file fallita.", "error");
    reader.readAsText(file);
  });
  el("scanMarket").addEventListener("change", () => {
    loadCandidateFiles();
  });
  el("businessMarket").addEventListener("change", () => {
    el("businessChannel").value = "";
    loadBusiness();
  });
  el("businessChannel").addEventListener("change", loadBusiness);
  el("exportActions").addEventListener("click", async (event) => {
    const button = event.target.closest("[data-export]");
    if (!button) return;
    const market = button.dataset.export;
    button.disabled = true;
    const original = button.textContent;
    button.textContent = "Esporto…";
    try {
      const result = await api("/api/export", { method: "POST", body: { market } });
      toast(`Export ${result.market}: ${result.count} file in ${result.directory}.`);
      await loadData();
      await loadSummary();
    } catch (error) {
      toast(error.message, "error");
    } finally {
      button.disabled = false;
      button.textContent = original;
    }
  });
  el("backupButton").addEventListener("click", async () => {
    const button = el("backupButton");
    button.disabled = true;
    button.textContent = "Backup in corso…";
    try {
      const result = await api("/api/backup", { method: "POST", body: {} });
      const missing = result.missing ? ` (${result.missing} assenti)` : "";
      toast(`Backup creato: ${result.created} database${missing} in ${result.directory}.`);
      await loadData();
      await loadSummary();
    } catch (error) {
      toast(error.message, "error");
    } finally {
      button.disabled = false;
      button.textContent = "Crea backup ora";
    }
  });
  window.addEventListener("resize", () => {
    if (state.view === "business" && state.business) {
      drawSalesChart(el("salesChart"), state.business.series || []);
      drawRoiChart(el("roiChart"), state.business.series || []);
    }
  });
}

async function boot() {
  bindEvents();
  try {
    await loadSummary();
  } catch (error) {
    setConnection(false, "offline");
    toast(error.message, "error");
  }
}

boot();
