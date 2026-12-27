"use strict";

const state = {
  summary: null,
  config: null,
  opportunities: null,
  business: null,
  harvesters: null,
  opportunityPage: 0,
  valuationPage: 0,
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
  if (name === "discovery") loadDiscovery();
  if (name === "harvester") loadHarvester();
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
  scan.innerHTML = '<option value="all">Tutti i prodotti Momox (auto)</option>' + marketOptions(false);
  if ([...scan.options].some((option) => option.value === previousScan)) {
    scan.value = previousScan;
  } else {
    scan.value = "all";
  }

  const discovery = el("discoveryMarket");
  const previousDiscovery = discovery.value;
  discovery.innerHTML = marketOptions(false);
  if ([...discovery.options].some((option) => option.value === previousDiscovery)) {
    discovery.value = previousDiscovery;
  }
  if (!discovery.value && state.summary) {
    discovery.value = state.summary.default_market;
  }

  const movementMarket = el("businessMovementMarket");
  const previousMovementMarket = movementMarket.value;
  movementMarket.innerHTML = marketOptions(false);
  if ([...movementMarket.options].some((option) => option.value === previousMovementMarket)) {
    movementMarket.value = previousMovementMarket;
  } else if (state.summary) {
    movementMarket.value = state.summary.default_market;
  }
  syncBusinessMovementMarket(business.value);
}

function syncBusinessMovementMarket(market) {
  if (!market || market === "globale") return;
  const select = el("businessMovementMarket");
  if ([...select.options].some((option) => option.value === market)) {
    select.value = market;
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

function clampPageSize(value, fallback) {
  const parsed = Number(value);
  if (!Number.isFinite(parsed) || parsed < 1) return fallback;
  return Math.min(Math.floor(parsed), 1000);
}

function resetPager(prefix) {
  el(`${prefix}Prev`).disabled = true;
  el(`${prefix}Next`).disabled = true;
  el(`${prefix}Page`).textContent = "—";
}

function updatePager(prefix, data) {
  const total = Number(data.total) || 0;
  const limit = Math.max(1, Number(data.limit) || 1);
  const offset = Math.max(0, Number(data.offset) || 0);
  const shown = (data.records || []).length;
  const pages = Math.max(1, Math.ceil(total / limit));
  const page = Math.min(Math.floor(offset / limit), pages - 1);
  el(`${prefix}Page`).textContent = total
    ? `Pagina ${number(page + 1)} di ${number(pages)}`
    : "Pagina 1 di 1";
  el(`${prefix}Prev`).disabled = page <= 0;
  el(`${prefix}Next`).disabled = total === 0 || offset + shown >= total;
}

async function loadOpportunities() {
  const market = el("opportunityMarket").value;
  const marketplace = el("opportunityMarketplace").value;
  const minMargin = el("opportunityMargin").value;
  const limit = clampPageSize(el("opportunityLimit").value, 100);
  const offset = state.opportunityPage * limit;
  const params = new URLSearchParams({
    market,
    limit: String(limit),
    offset: String(offset),
  });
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
    resetPager("opportunity");
    toast(error.message, "error");
  }
}

function renderOpportunities(data) {
  const container = el("opportunitiesTable");
  el("opportunityCount").textContent = data.warning
    ? data.warning
    : `${number(data.total)} occasioni con i filtri correnti · ${number(
        data.records.length,
      )} in pagina`;
  updatePager("opportunity", data);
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
  const limit = clampPageSize(el("valuationLimit").value, 500);
  const offset = state.valuationPage * limit;
  const params = new URLSearchParams({
    market,
    limit: String(limit),
    offset: String(offset),
  });
  if (status) params.set("status", status);
  try {
    const data = await api(`/api/valuations?${params}`);
    renderValuations(data);
  } catch (error) {
    el("valuationsTable").className = "table-wrap empty";
    el("valuationsTable").textContent = error.message;
    resetPager("valuation");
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
      )} in pagina${statuses ? ` · ${statuses}` : ""}`;
  updatePager("valuation", data);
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
    syncBusinessMovementMarket(el("businessMarket").value);
  } catch (error) {
    el("businessKpis").innerHTML = "";
    toast(error.message, "error");
  }
}

async function recordBusinessMovement(event) {
  event.preventDefault();
  const type = el("businessMovementType").value;
  const amount = el("businessMovementAmount").value;
  const description = el("businessMovementDescription").value;
  const body = {
    market: el("businessMovementMarket").value,
    date: el("businessMovementDate").value,
  };
  let endpoint;
  if (type === "income") {
    endpoint = "/api/business/sale";
    body.title = description || "Entrata generica";
    body.gross = amount;
    body.status = "paid";
  } else {
    endpoint = "/api/business/expense";
    body.description = description || "Uscita generica";
    body.category = "generale";
    body.amount = amount;
  }

  const result = el("businessFormResult");
  try {
    const data = await api(endpoint, { method: "POST", body });
    const id = data.sale_id ?? data.expense_id;
    const total = data.net_receipts ?? data.amount;
    const label = type === "income" ? "Entrata" : "Uscita";
    result.textContent = `${label} #${id} registrata su ${data.market}: ${total} €.`;
    result.className = "subtle small positive";
    el("businessMovementAmount").value = "";
    el("businessMovementDescription").value = "";
    await loadBusiness();
  } catch (error) {
    result.textContent = error.message;
    result.className = "subtle small negative";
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
let harvestPollTimer = null;
const HARVESTER_LABELS = {
  medimops: "Medimops",
  vinted: "Vinted",
  catalogs: "Cataloghi",
  googlebooks: "Google Books",
  musicbrainz: "MusicBrainz",
  ebay: "eBay GTIN",
  medimops_niche: "Medimops nicchie",
  nuove_fonti: "Nuove fonti",
};

async function loadScan() {
  await refreshScanStatus();
  await loadCandidateFiles("scan");
}

async function loadDiscovery() {
  await refreshScanStatus();
  await loadCandidateFiles("discovery");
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
  renderScanStatusInto(data, "scan");
  renderScanStatusInto(data, "discovery");
}

function renderScanStatusInto(data, prefix) {
  const statusText = el(`${prefix}StatusText`);
  const progress = el(`${prefix}Progress`);
  statusText.textContent = data.status;
  const lines = (data.progress || []).join("\n");
  progress.textContent = lines || "Nessun output.";
  progress.className = lines ? "" : "empty";
  const resultBox = el(`${prefix}Result`);
  const resultContent = el(`${prefix}ResultContent`);
  if (data.status === "completed" && data.result) {
    resultBox.hidden = false;
    const result = data.result;
    const counts = result.counts || {};
    const byMarket = Object.entries(result.by_market || {})
      .map(([m, info]) => `${esc(m)}: ${number((info.counts || {}).opportunities)} occasioni`)
      .join("<br>") || "—";
    const newTypes = (result.new_item_types || []).map((x) => `${esc(x.item_type)} (${number(x.count)})`).join(", ") || "nessuno";
    const extra = result.pipeline === "unified"
      ? `<dt>Chiamate Momox</dt><dd>${number(counts.momox_calls)}</dd>
         <dt>Riusate cache</dt><dd>${number(counts.reused)}</dd>
         <dt>Sotto soglia</dt><dd>${number(counts.below_threshold)}</dd>
         <dt>Esito per mercato</dt><dd>${byMarket}</dd>
         <dt>Nuovi tipi Momox rilevati</dt><dd>${newTypes}</dd>
         <dt>Export filter.py</dt><dd><code>${esc((result.exports || {}).annunci_campione_json || "—")}</code></dd>`
      : ["media", "discovery"].includes(result.pipeline)
        ? `<dt>Sorgente</dt><dd>${esc(result.source || "medimops")}</dd>
           <dt>Riusati</dt><dd>${number(counts.reused)}</dd>
           <dt>Tipo non consentito</dt><dd>${number(counts.wrong_item_type)}</dd>
           <dt>Tipo sconosciuto</dt><dd>${number(counts.unknown_item_type)}</dd>
           <dt>Sotto soglia</dt><dd>${number(counts.below_threshold)}</dd>`
        : `<dt>Sorgente</dt><dd>harvester storici</dd>`;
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
  const button = el(`${prefix}Start`);
  const defaultLabel = prefix === "scan" ? "Avvia scan" : "Avvia discovery";
  button.disabled = data.status === "running";
  button.textContent = data.status === "running" ? "Scan in corso…" : defaultLabel;
  el(`${prefix}Cancel`).disabled = data.status !== "running";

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
  const mode = el("scanMode") ? el("scanMode").value : "unified";
  if (mode === "legacy") {
    if (el("scanMarket").value === "all") {
      toast("Per la modalità classica scegli un mercato specifico, oppure usa Globale.", "error");
      return;
    }
    await startScanWith("scan", { pipeline: "legacy" });
    return;
  }
  await startScanWith("scan", { pipeline: mode });
}

async function startDiscoveryScan(event) {
  event.preventDefault();
  await startScanWith("discovery", { pipeline: "discovery" });
}

async function startScanWith(prefix, extra = {}) {
  const scrapers = [];
  if (el(`${prefix}Ebay`).checked) scrapers.push("ebay");
  if (el(`${prefix}Vinted`).checked) scrapers.push("vinted");
  if (el(`${prefix}Subito`).checked) scrapers.push("subito");
  const body = {
    market: el(`${prefix}Market`).value,
    input: el(`${prefix}Input`).value,
    options: {
      ...extra,
      reevaluate: el(`${prefix}Reevaluate`).checked,
      retry_errors: el(`${prefix}RetryErrors`).checked,
      force: el(`${prefix}Force`).checked,
      no_export: el(`${prefix}NoExport`).checked,
      limit: Number(el(`${prefix}Limit`).value) || 200,
      min_price: el(`${prefix}MinPrice`).value || null,
      scrapers: scrapers.length ? scrapers : null,
    },
  };
  try {
    await api("/api/scan", { method: "POST", body });
    toast(prefix === "scan" ? "Scan avviato." : "Discovery avviata.");
    await refreshScanStatus();
  } catch (error) {
    toast(error.message, "error");
  }
}

async function cancelScanRequest() {
  try {
    await api("/api/scan/cancel", { method: "POST", body: {} });
    toast("Annullamento richiesto.");
  } catch (error) {
    toast(error.message, "error");
  }
}

async function loadCandidateFiles(prefix = "scan") {
  try {
    const market = el(`${prefix}Market`).value;
    const query = market ? `?market=${encodeURIComponent(market)}` : "";
    const data = await api(`/api/candidates${query}`);
    const select = el(`${prefix}CandidateFile`);
    const previous = select.value;
    select.innerHTML = (data.files || [])
      .map((file) => {
        const key = file.key || file.name;
        const shortLabel = key.replace(/^legacy\//, "STORICO legacy/").replace(/^estrazione_libri\//, "ATTIVO estrazione_libri/");
        return `<option value="${esc(key)}">${esc(shortLabel)} (${fileSize(file.size_bytes)})</option>`;
      })
      .join("");
    if (!select.options.length) {
      select.innerHTML = '<option value="">Nessun file</option>';
    }
    if ([...select.options].some((option) => option.value === previous)) {
      select.value = previous;
    }
    el(`${prefix}CandidateInfo`).textContent = data.files.length
      ? `${number(data.files.length)} file disponibili.`
      : `Nessun file candidati trovato in ${(data.directories || []).join(", ") || "data/candidates"}.`;
  } catch (error) {
    toast(error.message, "error");
  }
}

async function loadCandidateIntoInput(prefix = "scan") {
  const name = el(`${prefix}CandidateFile`).value;
  if (!name) {
    toast("Seleziona un file.", "error");
    return;
  }
  try {
    const body = { name, market: el(`${prefix}Market`).value || null };
    const data = await api("/api/candidates/load", { method: "POST", body });
    el(`${prefix}Input`).value = data.content || "";
    toast(`Caricati ${number((data.content || "").split(/\n/).filter(Boolean).length)} codici.`);
  } catch (error) {
    toast(error.message, "error");
  }
}

async function loadAllCandidateFilesIntoInput(prefix = "scan") {
  try {
    const data = await api("/api/candidates/load", {
      method: "POST",
      body: { all: true, market: "all" },
    });
    const input = el(`${prefix}Input`);
    const existingLines = input.value.split(/\r?\n/).filter((l) => l.trim());
    const seenTokens = new Set(
      existingLines
        .map((l) => l.split("|")[0].split(",")[0].replace(/[\s-]/g, "").toUpperCase())
        .filter(Boolean),
    );
    const additions = [];
    for (const rawLine of (data.content || "").split(/\r?\n/)) {
      const line = rawLine.trim();
      if (!line) continue;
      const token = line.split("|")[0].trim().replace(/[\s-]/g, "").toUpperCase();
      if (token && !seenTokens.has(token)) {
        seenTokens.add(token);
        additions.push(line);
      }
    }
    const total = existingLines.length + additions.length;
    input.value = [...existingLines, ...additions].join("\n") + (total ? "\n" : "");
    el(`${prefix}CandidateInfo`).textContent =
      `Aggiunti ${number(additions.length)} nuovi codici da ${number(data.files_read)} file ` +
      `(${number(data.unique_codes)} codici validi unici trovati in tutti i file, ` +
      `${number(data.invalid_skipped)} righe non valide ignorate). Totale nel campo: ${number(total)}.`;
    toast(`Aggiunti ${number(additions.length)} nuovi codici da ${number(data.files_read)} file (totale ${number(total)}).`);
  } catch (error) {
    toast(error.message, "error");
  }
}

function bindLocalFile(event, prefix) {
  const file = event.target.files && event.target.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    el(`${prefix}Input`).value = String(reader.result || "");
    toast(`Caricato ${file.name}.`);
  };
  reader.onerror = () => toast("Lettura file fallita.", "error");
  reader.readAsText(file);
}

// ------------------------------------------------------------------ harvester
async function loadHarvester() {
  updateHarvestTargetUI();
  await loadHarvesters();
  await refreshHarvestStatus();
}

function updateHarvestTargetUI() {
  const target = el("harvestTarget").value;
  const usesMedimops = target === "medimops" || target === "all";
  el("harvestCatalogPanel").hidden = !usesMedimops;
  for (const id of ["harvestBatch", "harvestMinDelay", "harvestMaxDelay"]) {
    el(id).disabled = !usesMedimops;
  }
  const hints = {
    nuove_fonti: "Esegue Google Books → MusicBrainz → eBay. 'Limite nuovi codici' (0 = 200 per fonte) e 'Pagine max' (0 = default sicuri) valgono per fonte. Scrive un file unico in data/candidates/ caricabile nello Scan globale.",
    googlebooks: "Google Books API: ISBN_13 di singola edizione nelle nicchie ad alto riacquisto Momox, filtro severo sulla lingua. Limite = nuovi ISBN per il giro completo delle nicchie.",
    musicbrainz: "MusicBrainz API: barcode EAN/UPC reali separati automaticamente per formato CD o vinile. Rate limit rispettato >=1 richiesta/secondo. Per '0 = tutti' usa tetto pagine sicuro.",
    ebay: "eBay Browse API: GTIN reali da getItem con cache item/epid e budget giornaliero (niente spam di chiamate). Sort newlyListed per nuovi annunci.",
    medimops_niche: "Nicchie Medimops extra (medicina, concorsi, 4K, jazz LP, PS4/Nintendo) con salto automatico degli URL prodotto gia' scaricati in passato.",
    all: "Medimops usa batch, limite e delay; Vinted usa 'Pagine max per catalogo'; Cataloghi usa 'Limite nuovi codici'. I tre giri storici sono sequenziali.",
    medimops: "Batch, limite, pagine e delay valgono per Medimops.",
    vinted: "Vinted estrae ISBN dai titoli degli annunci: usa 'Pagine max per catalogo' (0 = 10). Non scarica le pagine dettaglio.",
    catalogs: "Cataloghi Simone/Open Library: 'Limite nuovi codici' (0 = fino ad Annulla). Batch e delay non si applicano.",
  };
  el("harvestTargetHint").textContent = hints[target] || "";
}

async function loadHarvesters() {
  try {
    const data = await api("/api/harvesters");
    state.harvesters = data;
    renderHarvestCatalogList(data.catalogs || []);
    renderHarvestMarkets(data.markets || []);
  } catch (error) {
    toast(error.message, "error");
  }
}

function renderHarvestCatalogList(catalogs) {
  const container = el("harvestCatalogList");
  if (!catalogs.length) {
    container.className = "stack empty";
    container.textContent = "Nessun catalogo configurato.";
    return;
  }
  container.className = "stack";
  const selected = state.harvestSelection || new Set(catalogs.map((item) => item.key));
  container.innerHTML = catalogs
    .map(
      (catalog) => `<label class="harvest-catalog">
        <input type="checkbox" data-catalog-key="${esc(catalog.key)}" ${selected.has(catalog.key) ? "checked" : ""} />
        <span><strong>${esc(catalog.name)}</strong> <span class="subtle small">[${esc(catalog.market)}]</span></span>
        <span class="subtle small">min ${esc(catalog.min_list_price || "—")} € · ${esc(catalog.profit_hint || "nessuna euristica")}</span>
      </label>`,
    )
    .join("");
}

function selectedCatalogKeys() {
  return [
    ...document.querySelectorAll("#harvestCatalogList input[data-catalog-key]:checked"),
  ].map((input) => input.dataset.catalogKey);
}

function renderHarvestMarkets(markets) {
  const container = el("harvestCatalogs");
  container.className = "table-wrap";
  container.innerHTML = `<table>
    <thead><tr><th>Mercato</th><th class="num">Candidati Medimops</th><th>File</th></tr></thead>
    <tbody>${markets
      .map(
        (market) => `<tr>
          ${td(esc(market.label || market.market))}
          ${td(number(market.harvest_candidates), "num")}
          ${td(market.candidate_file && market.candidate_file.exists ? esc(market.candidate_file.path) : "—")}
        </tr>`,
      )
      .join("")}</tbody>
  </table>`;
}

async function refreshHarvestStatus() {
  try {
    const data = await api("/api/harvest/status");
    renderHarvestStatus(data);
  } catch (error) {
    toast(error.message, "error");
  }
}

function renderHarvestStatus(data) {
  const current = data.current ? ` · ${HARVESTER_LABELS[data.current] || data.current}` : "";
  el("harvestStatusText").textContent = `${data.status}${current}`;
  const lines = (data.progress || []).join("\n");
  const progress = el("harvestProgress");
  progress.textContent = lines || "Nessun output.";
  progress.className = lines ? "" : "empty";
  el("harvestStart").disabled = data.status === "running";
  el("harvestStart").textContent = data.status === "running" ? "Harvester in corso…" : "Avvia harvester";
  el("harvestCancel").disabled = data.status !== "running";

  const resultBox = el("harvestResult");
  const resultContent = el("harvestResultContent");
  const runs = data.runs || [];
  const runsHtml = runs.length
    ? `<div class="table-wrap"><table>
        <thead><tr><th>Harvester</th><th>Stato</th><th class="num">Nuovi codici</th></tr></thead>
        <tbody>${runs
          .map(
            (run) => `<tr>
              ${td(esc(run.label || HARVESTER_LABELS[run.harvester] || run.harvester))}
              ${td(esc(run.status))}
              ${td(number(run.new_items), "num")}
            </tr>`,
          )
          .join("")}</tbody>
      </table></div>`
    : "";
  if (data.status === "completed" && data.result) {
    resultBox.hidden = false;
    const stats = data.result.stats || {};
    const markets = data.result.markets || {};
    resultContent.innerHTML = `${runsHtml}<div class="kv">
      <dt>Nuovi codici</dt><dd>${number(stats.new_items)}</dd>
      <dt>Duplicati</dt><dd>${number(stats.duplicates)}</dd>
      <dt>Senza codice</dt><dd>${number(stats.skipped_no_code)}</dd>
      <dt>Filtrati</dt><dd>${number(stats.skipped_filter)}</dd>
      <dt>Codici non validi</dt><dd>${number(stats.skipped_invalid)}</dd>
      <dt>Mercati</dt><dd>${number(Object.keys(markets).length)}</dd>
    </div>`;
  } else if (data.status === "failed") {
    resultBox.hidden = false;
    resultContent.innerHTML = `${runsHtml}<p class="negative">${esc(data.error || "Harvester fallito.")}</p>`;
  } else if (data.status === "cancelled") {
    resultBox.hidden = false;
    resultContent.innerHTML = `${runsHtml}<p class="subtle">Estrazione interrotta.</p>`;
  } else {
    resultBox.hidden = true;
  }

  if (data.status === "running") {
    if (!harvestPollTimer) harvestPollTimer = setInterval(refreshHarvestStatus, 2000);
  } else if (harvestPollTimer) {
    clearInterval(harvestPollTimer);
    harvestPollTimer = null;
  }
}

async function startHarvest(event) {
  event.preventDefault();
  const target = el("harvestTarget").value;
  const catalogs = selectedCatalogKeys();
  if ((target === "medimops" || target === "all") && !catalogs.length) {
    toast("Seleziona almeno un catalogo Medimops.", "error");
    return;
  }
  const body = {
    target,
    catalogs,
    limit: Number(el("harvestLimit").value) || 0,
    batch_size: Number(el("harvestBatch").value) || 100,
    max_pages: Number(el("harvestPages").value) || 0,
    min_delay: el("harvestMinDelay").value || null,
    max_delay: el("harvestMaxDelay").value || null,
    write_files: el("harvestWriteFiles").checked,
  };
  try {
    await api("/api/harvest", { method: "POST", body });
    toast("Harvester avviato.");
    await refreshHarvestStatus();
  } catch (error) {
    toast(error.message, "error");
  }
}

async function cancelHarvestRequest() {
  try {
    await api("/api/harvest/cancel", { method: "POST", body: {} });
    toast("Annullamento richiesto.");
  } catch (error) {
    toast(error.message, "error");
  }
}

async function syncCandidateFiles() {
  const button = el("harvestSyncFiles");
  const result = el("harvestSyncResult");
  button.disabled = true;
  button.textContent = "Rigenerazione…";
  try {
    const data = await api("/api/harvest/sync-files", { method: "POST", body: {} });
    result.textContent = `${number(data.count)} file rigenerati nei database dei mercati.`;
    result.className = "subtle small positive";
    await loadHarvesters();
  } catch (error) {
    result.textContent = error.message;
    result.className = "subtle small negative";
    toast(error.message, "error");
  } finally {
    button.disabled = false;
    button.textContent = "Rigenera file da DB";
  }
}

function loadConfig() {
  renderConfig();
}

function cfgInput(label, path, value, type = "text", attrs = "") {
  const safeValue = value === null || value === undefined ? "" : String(value);
  return `<label class="config-field"><span>${esc(label)}</span><input type="${type}" data-cfg="${esc(
    path,
  )}" value="${esc(safeValue)}" ${attrs} /></label>`;
}

function cfgCheck(label, path, checked) {
  return `<label class="config-check"><input type="checkbox" data-cfg="${esc(path)}" ${
    checked ? "checked" : ""
  } /><span>${esc(label)}</span></label>`;
}

function cfgSelect(label, path, value, options) {
  const opts = options
    .map((opt) => {
      const v = typeof opt === "string" ? opt : opt.value;
      const t = typeof opt === "string" ? opt : opt.label;
      return `<option value="${esc(v)}" ${String(value) === String(v) ? "selected" : ""}>${esc(t)}</option>`;
    })
    .join("");
  return `<label class="config-field"><span>${esc(label)}</span><select data-cfg="${esc(
    path,
  )}">${opts}</select></label>`;
}

function cfgTextarea(label, path, value, help = "") {
  const safeValue = value === null || value === undefined ? "" : String(value);
  return `<label class="config-field" style="grid-column:1/-1"><span>${esc(label)}</span><textarea data-cfg="${esc(
    path,
  )}" rows="2">${esc(safeValue)}</textarea>${help ? `<span class="config-note">${esc(help)}</span>` : ""}</label>`;
}

function cfgListValue(value) {
  if (Array.isArray(value)) return value.join(", ");
  if (value === null || value === undefined) return "";
  return String(value);
}

function renderConfig() {
  const config = state.config;
  const container = el("configContent");
  if (!config) {
    container.className = "stack empty";
    container.textContent = "Nessuna configurazione caricata.";
    return;
  }
  container.className = "stack";

  const general = config.general || {};
  const paths = config.paths || {};
  const business = config.business || {};
  const markets = config.markets || {};
  const integrations = config.integrations || {};
  const credentials = config.credentials || {};

  const marketNames = Object.keys(markets);
  const marketOptions = marketNames.map((name) => ({ value: name, label: name }));

  const marketPanels = Object.entries(markets)
    .map(([name, market]) => renderMarketEditor(name, market))
    .join("");

  const credentialItems = Object.entries(credentials)
    .map(
      ([name, present]) =>
        `<dt>${esc(name)}</dt><dd><span class="pill ${present ? "ok" : "error"}">${
          present ? "presente" : "assente"
        }</span></dd>`,
    )
    .join("");

  container.innerHTML = `
    <article class="panel">
      <div class="panel-head"><h3>Generale</h3>${badge("progetto")}</div>
      <div class="config-grid">
        ${cfgInput("Valuta", "general.currency", general.currency, "text", 'maxlength="3"')}
        ${cfgInput("Fuso orario", "general.timezone", general.timezone)}
        ${cfgSelect("Mercato predefinito", "general.default_market", general.default_market, marketOptions)}
        ${cfgInput("Versione config", "version", config.version ?? 1, "number", 'min="1" step="1"')}
      </div>
      <p class="config-note" style="margin-top:0.7rem">File: <code>${esc(
        config.config_path || "(predefinito)",
      )}</code>. Le credenziali restano in <code>.env</code> e non vengono salvate qui.</p>
    </article>

    <article class="panel">
      <div class="panel-head"><h3>Percorsi</h3>${badge("relativi alla radice o assoluti")}</div>
      <div class="config-grid">
        ${cfgInput("Cartella dati", "paths.data_dir", paths.data_dir)}
        ${cfgInput("DB libri (legacy)", "paths.books_db", paths.books_db)}
        ${cfgInput("DB giochi (legacy)", "paths.games_db", paths.games_db)}
        ${cfgInput("DB business globale", "paths.business_db", paths.business_db)}
        ${cfgInput("Cartella export", "paths.exports_dir", paths.exports_dir)}
        ${cfgInput("Risultati legacy", "paths.legacy_results", paths.legacy_results)}
      </div>
    </article>

    <article class="panel">
      <div class="panel-head">
        <h3>Mercati e regole</h3>
        <div class="actions" style="margin:0">
          <button id="configAddMarket" class="button secondary" type="button">Aggiungi mercato</button>
        </div>
      </div>
      <p class="config-note">Qui configuri le regole di decisione: soglia riacquisto, margine lordo minimo e stime di costo. Modifiche strutturali (DB, pipeline) richiedono attenzione.</p>
      <div id="configMarkets" class="stack" style="margin-top:0.85rem">${marketPanels}</div>
    </article>

    <article class="panel">
      <div class="panel-head"><h3>Integrazioni</h3>${badge("senza segreti")}</div>
      <div class="stack">
        ${renderIntegrationEditor("momox", "Momox", integrations.momox || {}, [
          ["enabled", "Abilitata", "bool"],
          ["endpoint", "Endpoint", "text"],
          ["marketplace_id", "Marketplace ID", "text"],
          ["min_delay", "Delay minimo (s)", "number", 'min="0" step="0.1"'],
          ["max_delay", "Delay massimo (s)", "number", 'min="0" step="0.1"'],
          ["retries", "Retry", "number", 'min="0" step="1"'],
        ])}
        ${renderIntegrationEditor("medimops", "Medimops", integrations.medimops || {}, [
          ["enabled", "Abilitata", "bool"],
          ["min_delay", "Delay minimo (s)", "number", 'min="0" step="0.1"'],
          ["max_delay", "Delay massimo (s)", "number", 'min="0" step="0.1"'],
          ["timeout", "Timeout (s)", "number", 'min="0.1" step="0.1"'],
          ["retries", "Retry", "number", 'min="1" step="1"'],
        ])}
        ${renderIntegrationEditor("ebay", "eBay", integrations.ebay || {}, [
          ["enabled", "Abilitata", "bool"],
          ["marketplace_id", "Marketplace ID", "text"],
          ["environment", "Ambiente", "text"],
          ["category_ids", "Category IDs", "text"],
          ["condition", "Condizioni", "text"],
          ["delay_min", "Delay minimo (s)", "number", 'min="0" step="0.1"'],
          ["delay_max", "Delay massimo (s)", "number", 'min="0" step="0.1"'],
        ])}
        ${renderIntegrationEditor("vinted", "Vinted", integrations.vinted || {}, [
          ["enabled", "Abilitata", "bool"],
          ["domain", "Dominio", "text"],
          ["max_pages", "Pagine max", "number", 'min="1" step="1"'],
          ["per_page", "Risultati per pagina", "number", 'min="1" step="1"'],
          ["request_delay", "Delay richiesta (s)", "number", 'min="0" step="0.1"'],
        ])}
        ${renderIntegrationEditor("subito", "Subito", integrations.subito || {}, [
          ["enabled", "Abilitata", "bool"],
          ["impersonate", "Browser impersonato", "text"],
          ["timeout", "Timeout (s)", "number", 'min="0.1" step="0.1"'],
          ["max_retries", "Retry", "number", 'min="1" step="1"'],
          ["retry_backoff", "Backoff retry", "number", 'min="0" step="0.1"'],
          ["min_delay", "Delay minimo (s)", "number", 'min="0" step="0.1"'],
          ["max_delay", "Delay massimo (s)", "number", 'min="0" step="0.1"'],
          ["category", "Categoria (opzionale)", "text"],
          ["shippable_only", "Solo annunci spedibili", "bool"],
        ])}
      </div>
    </article>

    <article class="panel">
      <div class="panel-head"><h3>Business</h3></div>
      <div class="config-grid">
        ${cfgInput("Database business globale", "business.database", business.database)}
        ${cfgInput("Valuta", "business.currency", business.currency, "text", 'maxlength="3"')}
        ${cfgSelect("Mercato predefinito", "business.default_market", business.default_market, marketOptions)}
      </div>
    </article>

    <article class="panel">
      <div class="panel-head"><h3>Credenziali</h3>${badge("solo presenza")}</div>
      <dl class="kv">${credentialItems}</dl>
      <p class="config-note" style="margin-top:0.8rem">I valori non vengono mai letti, stampati né salvati dalla dashboard.</p>
    </article>
  `;
}

function renderIntegrationEditor(key, label, integration, fields) {
  const rows = fields
    .map(([field, fieldLabel, type, attrs = ""]) => {
      const path = `integrations.${key}.${field}`;
      const value = integration[field];
      if (type === "bool") return cfgCheck(fieldLabel, path, Boolean(value));
      return cfgInput(fieldLabel, path, value ?? "", type === "number" ? "number" : "text", attrs);
    })
    .join("");
  return `<div class="config-market">
    <h4>${esc(label)}</h4>
    <div class="config-grid">${rows}</div>
  </div>`;
}

function renderMarketEditor(name, market) {
  const estimates = market.estimates || {};
  const media = market.media || null;
  const discovery = market.discovery || null;
  const pipeline = market.pipeline || "books";
  const mediaBlock = media
    ? `<hr class="config-divider" />
       <div class="panel-head" style="margin:0.5rem 0"><h4 style="margin:0">Media</h4><button class="button secondary" type="button" data-remove-media="${esc(name)}">Rimuovi media</button></div>
       <div class="config-grid">
         ${cfgInput("Provider valutazione", `markets.${name}.media.valuation_provider`, media.valuation_provider || "momox")}
         ${cfgInput("Sorgente", `markets.${name}.media.source`, media.source || "medimops")}
         ${cfgTextarea("Item types (virgola)", `markets.${name}.media.item_types`, cfgListValue(media.item_types), "Es: game, videogame")}
         ${cfgTextarea("Scraper (virgola)", `markets.${name}.media.scrapers`, cfgListValue(media.scrapers), "Valori: ebay, vinted, subito")}
         ${cfgInput("eBay category IDs", `markets.${name}.media.ebay_category_ids`, media.ebay_category_ids || "")}
         ${cfgInput("eBay condition", `markets.${name}.media.ebay_condition`, media.ebay_condition || "")}
         ${cfgCheck("Consenti item_type sconosciuto", `markets.${name}.media.allow_unknown_item_type`, Boolean(media.allow_unknown_item_type))}
       </div>`
    : "";
  const discoveryBlock = discovery
    ? `<hr class="config-divider" />
       <div class="panel-head" style="margin:0.5rem 0"><h4 style="margin:0">Discovery</h4><button class="button secondary" type="button" data-remove-discovery="${esc(name)}">Rimuovi discovery</button></div>
       <div class="config-grid">
         ${cfgInput("Sorgente", `markets.${name}.discovery.source`, discovery.source || "medimops")}
         ${cfgTextarea("Item types (virgola)", `markets.${name}.discovery.item_types`, cfgListValue(discovery.item_types))}
         ${cfgTextarea("Scraper (virgola)", `markets.${name}.discovery.scrapers`, cfgListValue(discovery.scrapers))}
         ${cfgInput("eBay category IDs", `markets.${name}.discovery.ebay_category_ids`, discovery.ebay_category_ids || "")}
         ${cfgInput("eBay condition", `markets.${name}.discovery.ebay_condition`, discovery.ebay_condition || "")}
         ${cfgCheck("Consenti item_type sconosciuto", `markets.${name}.discovery.allow_unknown_item_type`, Boolean(discovery.allow_unknown_item_type))}
       </div>`
    : "";
  return `<section class="config-market" data-market-section="${esc(name)}">
    <div class="panel-head" style="margin-bottom:0.7rem">
      <h3 style="font-size:1rem">${esc(market.label || name)} <span class="subtle small">(${esc(name)})</span></h3>
      <div class="actions" style="margin:0">
        ${!media ? `<button class="button secondary" type="button" data-add-media="${esc(name)}">Aggiungi media</button>` : ""}
        ${!discovery ? `<button class="button secondary" type="button" data-add-discovery="${esc(name)}">Aggiungi discovery</button>` : ""}
        <button class="button secondary" type="button" data-remove-market="${esc(name)}">Rimuovi</button>
      </div>
    </div>
    <div class="config-grid">
      ${cfgCheck("Abilitato", `markets.${name}.enabled`, Boolean(market.enabled))}
      ${cfgInput("Etichetta", `markets.${name}.label`, market.label || "")}
      ${cfgSelect("Pipeline", `markets.${name}.pipeline`, pipeline, ["books", "media"])}
      ${cfgInput("Valuta", `markets.${name}.currency`, market.currency || "EUR", "text", 'maxlength="3"')}
      ${cfgInput("Database mercato", `markets.${name}.database`, market.database || "")}
      ${cfgInput("Database business", `markets.${name}.business_database`, market.business_database || "")}
      ${cfgInput("Soglia riacquisto (EUR)", `markets.${name}.min_buyback_price`, market.min_buyback_price, "number", 'min="0" step="0.01"')}
      ${cfgInput("Margine lordo minimo (EUR)", `markets.${name}.min_gross_margin`, market.min_gross_margin, "number", 'min="0" step="0.01"')}
    </div>
    <hr class="config-divider" />
    <h4>Stime costi</h4>
    <div class="config-grid">
      ${cfgInput("Spedizione entrata", `markets.${name}.estimates.inbound_shipping`, estimates.inbound_shipping, "number", 'min="0" step="0.01"')}
      ${cfgInput("Spedizione uscita", `markets.${name}.estimates.outbound_shipping`, estimates.outbound_shipping, "number", 'min="0" step="0.01"')}
      ${cfgInput("Commissione marketplace (%)", `markets.${name}.estimates.marketplace_fee_percent`, estimates.marketplace_fee_percent, "number", 'min="0" max="100" step="0.01"')}
      ${cfgInput("Packaging", `markets.${name}.estimates.packaging`, estimates.packaging, "number", 'min="0" step="0.01"')}
    </div>
    ${mediaBlock}
    ${discoveryBlock}
  </section>`;
}

function parseCfgList(raw) {
  return String(raw || "")
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function setNested(target, path, value) {
  const parts = path.split(".");
  let current = target;
  for (let i = 0; i < parts.length - 1; i += 1) {
    const part = parts[i];
    if (!(part in current) || typeof current[part] !== "object" || current[part] === null) {
      current[part] = {};
    }
    current = current[part];
  }
  current[parts[parts.length - 1]] = value;
}

function collectConfigForm() {
  const config = JSON.parse(JSON.stringify(state.config || {}));
  // Rimuovi campi solo-lettura/non Config.
  delete config.config_path;
  delete config.credentials;

  const inputs = document.querySelectorAll("#configContent [data-cfg]");
  inputs.forEach((input) => {
    const path = input.dataset.cfg;
    let value;
    if (input.type === "checkbox") {
      value = input.checked;
    } else if (input.type === "number") {
      const raw = input.value.trim();
      value = raw === "" ? null : Number(raw);
    } else {
      value = input.value;
    }

    if (path.endsWith(".item_types") || path.endsWith(".scrapers")) {
      value = parseCfgList(value);
    }
    if (path.endsWith(".per_page") && (value === 0 || value === null || value === "")) {
      value = null;
    }
    // Campi opzionali stringa: vuoto -> null/omesso dove appropriato.
    if (["ebay_category_ids", "ebay_condition", "business_database"].some((k) => path.endsWith(`.${k}`))) {
      if (value === "") value = null;
    }
    setNested(config, path, value);
  });

  // Normalizza mercati: assicurati che estimate/media/discovery abbiano la forma giusta.
  for (const [name, market] of Object.entries(config.markets || {})) {
    if (market.business_database === null || market.business_database === undefined) {
      delete market.business_database;
    }
    if (market.media) {
      if (market.media.ebay_category_ids === null) market.media.ebay_category_ids = "";
      if (market.media.ebay_condition === null) market.media.ebay_condition = "";
    } else {
      delete market.media;
    }
    if (market.discovery) {
      if (market.discovery.ebay_category_ids === null) market.discovery.ebay_category_ids = "";
      if (market.discovery.ebay_condition === null) market.discovery.ebay_condition = "";
    } else {
      delete market.discovery;
    }
    // Se pipeline media ma manca media, crea default minimo.
    if (market.pipeline === "media" && !market.media) {
      market.media = {
        valuation_provider: "momox",
        item_types: ["item"],
        scrapers: ["ebay", "vinted", "subito"],
        ebay_category_ids: "",
        ebay_condition: "USED_EXCELLENT|USED_VERY_GOOD|USED_GOOD|USED_ACCEPTABLE",
        allow_unknown_item_type: false,
      };
    }
    if (market.pipeline !== "media") {
      delete market.media;
    }
  }

  // Integrazioni: normalizza stringhe opzionali.
  if (config.integrations?.ebay) {
    if (config.integrations.ebay.category_ids === null) config.integrations.ebay.category_ids = "";
    if (config.integrations.ebay.condition === null) config.integrations.ebay.condition = "";
  }

  // version deve essere int
  if (config.version !== null && config.version !== undefined) {
    config.version = Number(config.version);
  }
  return config;
}

async function saveConfig() {
  const button = el("configSave");
  const result = el("configSaveResult");
  button.disabled = true;
  button.textContent = "Salvataggio…";
  result.textContent = "";
  result.className = "subtle small";
  try {
    const payload = collectConfigForm();
    const response = await api("/api/config", { method: "POST", body: payload });
    state.config = response.configuration;
    renderConfig();
    toast("Configurazione salvata.");
    result.textContent = `Salvata in ${response.config_path}. Alcune modifiche richiedono il riavvio degli scan in corso.`;
    result.className = "subtle small positive";
    await loadSummary();
  } catch (error) {
    result.textContent = error.message;
    result.className = "subtle small negative";
    toast(error.message, "error");
  } finally {
    button.disabled = false;
    button.textContent = "Salva configurazione";
  }
}

async function resetConfig() {
  try {
    state.config = await api("/api/config");
    renderConfig();
    el("configSaveResult").textContent = "Modifiche annullate.";
    el("configSaveResult").className = "subtle small";
  } catch (error) {
    toast(error.message, "error");
  }
}

function addMarketConfig() {
  const name = window.prompt("Nome chiave del nuovo mercato (es: vinyl2, books_uk):", "");
  if (!name) return;
  const key = name.trim().toLowerCase().replace(/[^a-z0-9_-]/g, "");
  if (!key) {
    toast("Nome mercato non valido.", "error");
    return;
  }
  if (state.config?.markets?.[key]) {
    toast(`Il mercato '${key}' esiste già.`, "error");
    return;
  }
  const pipeline = window.confirm("OK = pipeline media, Annulla = pipeline books") ? "media" : "books";
  const market = {
    enabled: true,
    label: key,
    pipeline,
    database: `data/markets/${key}.db`,
    business_database: `data/business/${key}.db`,
    min_buyback_price: pipeline === "media" ? 8 : 6.5,
    min_gross_margin: 4,
    currency: "EUR",
    estimates: {
      inbound_shipping: 0,
      outbound_shipping: 2.5,
      marketplace_fee_percent: 0,
      packaging: 0.2,
    },
  };
  if (pipeline === "media") {
    market.media = {
      valuation_provider: "momox",
      item_types: [key],
      scrapers: ["ebay", "vinted", "subito"],
      ebay_category_ids: "",
      ebay_condition: "USED_EXCELLENT|USED_VERY_GOOD|USED_GOOD|USED_ACCEPTABLE",
      allow_unknown_item_type: false,
    };
  }
  state.config.markets[key] = market;
  renderConfig();
  toast(`Mercato '${key}' aggiunto. Ricorda di salvare.`);
}

function removeMarketConfig(name) {
  const markets = state.config?.markets || {};
  if (Object.keys(markets).length <= 1) {
    toast("Deve restare almeno un mercato.", "error");
    return;
  }
  if (!window.confirm(`Rimuovere il mercato '${name}' dalla configurazione? I database non verranno cancellati.`)) {
    return;
  }
  delete markets[name];
  if (state.config.general?.default_market === name) {
    state.config.general.default_market = Object.keys(markets)[0];
  }
  if (state.config.business?.default_market === name) {
    state.config.business.default_market = Object.keys(markets)[0];
  }
  renderConfig();
  toast(`Mercato '${name}' rimosso. Ricorda di salvare.`);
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
    if (state.view === "scan" || state.view === "discovery") await refreshScanStatus();
    if (state.view === "harvester") await loadHarvester();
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
    state.opportunityPage = 0;
    loadOpportunities();
  });
  el("opportunityMarket").addEventListener("change", () => {
    el("opportunityMarketplace").value = "";
    state.opportunityPage = 0;
    loadOpportunities();
  });
  el("opportunityMarketplace").addEventListener("change", () => {
    state.opportunityPage = 0;
    loadOpportunities();
  });
  el("opportunityPrev").addEventListener("click", () => {
    state.opportunityPage = Math.max(0, state.opportunityPage - 1);
    loadOpportunities();
  });
  el("opportunityNext").addEventListener("click", () => {
    state.opportunityPage += 1;
    loadOpportunities();
  });
  el("valuationFilters").addEventListener("submit", (event) => {
    event.preventDefault();
    state.valuationPage = 0;
    loadValuations();
  });
  el("valuationMarket").addEventListener("change", () => {
    state.valuationPage = 0;
    loadValuations();
  });
  el("valuationStatus").addEventListener("change", () => {
    state.valuationPage = 0;
    loadValuations();
  });
  el("valuationPrev").addEventListener("click", () => {
    state.valuationPage = Math.max(0, state.valuationPage - 1);
    loadValuations();
  });
  el("valuationNext").addEventListener("click", () => {
    state.valuationPage += 1;
    loadValuations();
  });
  el("businessFilters").addEventListener("submit", (event) => {
    event.preventDefault();
    loadBusiness();
  });
  el("businessMovementForm").addEventListener("submit", recordBusinessMovement);
  el("scanForm").addEventListener("submit", startScan);
  el("scanCancel").addEventListener("click", cancelScanRequest);
  el("scanCandidateLoad").addEventListener("click", () => loadCandidateIntoInput("scan"));
  el("scanCandidateLoadAll").addEventListener("click", () => loadAllCandidateFilesIntoInput("scan"));
  el("scanCandidateUpload").addEventListener("change", (event) => {
    bindLocalFile(event, "scan");
  });
  el("scanMarket").addEventListener("change", () => {
    loadCandidateFiles("scan");
  });

  el("discoveryForm").addEventListener("submit", startDiscoveryScan);
  el("discoveryCancel").addEventListener("click", cancelScanRequest);
  el("discoveryCandidateLoad").addEventListener("click", () =>
    loadCandidateIntoInput("discovery"),
  );
  el("discoveryCandidateLoadAll").addEventListener("click", () =>
    loadAllCandidateFilesIntoInput("discovery"),
  );
  el("discoveryCandidateUpload").addEventListener("change", (event) => {
    bindLocalFile(event, "discovery");
  });
  el("discoveryMarket").addEventListener("change", () => {
    loadCandidateFiles("discovery");
  });

  el("harvestForm").addEventListener("submit", startHarvest);
  el("harvestTarget").addEventListener("change", updateHarvestTargetUI);
  el("harvestCancel").addEventListener("click", cancelHarvestRequest);
  el("harvestSyncFiles").addEventListener("click", syncCandidateFiles);
  el("harvestCatalogList").addEventListener("change", () => {
    state.harvestSelection = new Set(selectedCatalogKeys());
  });
  el("businessMarket").addEventListener("change", () => {
    el("businessChannel").value = "";
    loadBusiness();
  });
  el("businessChannel").addEventListener("change", loadBusiness);
  el("configSave").addEventListener("click", saveConfig);
  el("configReset").addEventListener("click", resetConfig);
  el("configContent").addEventListener("click", (event) => {
    const addMarket = event.target.closest("#configAddMarket");
    if (addMarket) {
      state.config = { ...state.config, ...collectConfigForm(), config_path: state.config.config_path, credentials: state.config.credentials };
      addMarketConfig();
      return;
    }
    const removeMarket = event.target.closest("[data-remove-market]");
    if (removeMarket) {
      state.config = { ...state.config, ...collectConfigForm(), config_path: state.config.config_path, credentials: state.config.credentials };
      removeMarketConfig(removeMarket.dataset.removeMarket);
      return;
    }
    const addMedia = event.target.closest("[data-add-media]");
    if (addMedia) {
      state.config = { ...state.config, ...collectConfigForm(), config_path: state.config.config_path, credentials: state.config.credentials };
      const name = addMedia.dataset.addMedia;
      const market = state.config.markets[name];
      if (market && !market.media) {
        market.media = {
          valuation_provider: "momox",
          source: "medimops",
          item_types: [name],
          scrapers: ["ebay", "vinted", "subito"],
          ebay_category_ids: "",
          ebay_condition: "USED_EXCELLENT|USED_VERY_GOOD|USED_GOOD|USED_ACCEPTABLE",
          allow_unknown_item_type: false,
        };
        renderConfig();
        toast(`Sezione media aggiunta a '${name}'. Ricorda di salvare.`);
      }
      return;
    }
    const addDiscovery = event.target.closest("[data-add-discovery]");
    if (addDiscovery) {
      state.config = { ...state.config, ...collectConfigForm(), config_path: state.config.config_path, credentials: state.config.credentials };
      const name = addDiscovery.dataset.addDiscovery;
      const market = state.config.markets[name];
      if (market && !market.discovery) {
        market.discovery = {
          source: "medimops",
          item_types: market.media?.item_types?.length ? [...market.media.item_types] : [name],
          scrapers: ["ebay", "vinted", "subito"],
          ebay_category_ids: "",
          ebay_condition: "USED_EXCELLENT|USED_VERY_GOOD|USED_GOOD|USED_ACCEPTABLE",
          allow_unknown_item_type: false,
        };
        renderConfig();
        toast(`Sezione discovery aggiunta a '${name}'. Ricorda di salvare.`);
      }
      return;
    }
    const removeMedia = event.target.closest("[data-remove-media]");
    if (removeMedia) {
      state.config = { ...state.config, ...collectConfigForm(), config_path: state.config.config_path, credentials: state.config.credentials };
      const name = removeMedia.dataset.removeMedia;
      if (state.config.markets[name]) {
        delete state.config.markets[name].media;
        if (state.config.markets[name].pipeline === "media") {
          state.config.markets[name].pipeline = "books";
        }
        renderConfig();
        toast(`Sezione media rimossa da '${name}'. Ricorda di salvare.`);
      }
      return;
    }
    const removeDiscovery = event.target.closest("[data-remove-discovery]");
    if (removeDiscovery) {
      state.config = { ...state.config, ...collectConfigForm(), config_path: state.config.config_path, credentials: state.config.credentials };
      const name = removeDiscovery.dataset.removeDiscovery;
      if (state.config.markets[name]) {
        delete state.config.markets[name].discovery;
        renderConfig();
        toast(`Sezione discovery rimossa da '${name}'. Ricorda di salvare.`);
      }
    }
  });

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
