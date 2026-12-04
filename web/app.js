"use strict";

const glyphs = {
  grid: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  layers: '<path d="m12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5M3 16l9 5 9-5"/>',
  sliders: '<path d="M4 7h6m4 0h6M4 12h10m4 0h2M4 17h3m4 0h9M10 5v4m4 1v4m-7 1v4"/>',
  user: '<path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
  wallet: '<path d="M20 8V6a2 2 0 0 0-2-2H5a2 2 0 0 0 0 4h15a1 1 0 0 1 1 1v3m-18-6v12a2 2 0 0 0 2 2h15a1 1 0 0 0 1-1v-3m-4-4h5v4h-5a2 2 0 0 1 0-4Z"/>',
  chart: '<path d="M3 3v18h18M7 15l4-4 3 3 6-7m-4 0h4v4"/>',
  scan: '<path d="M4 11a8 8 0 0 1 14-4l2 2m0-5v5h-5m5 4a8 8 0 0 1-14 4l-2-2m0 5v-5h5"/>',
  next: '<path d="m9 18 6-6-6-6"/>',
  route: '<path d="M7 17 17 7M7 7h10v10"/>',
  antenna: '<circle cx="12" cy="12" r="2"/><path d="M16 8a6 6 0 0 1 0 8M8 16a6 6 0 0 1 0-8m11-3a10 10 0 0 1 0 14M5 19a10 10 0 0 1 0-14"/>',
  pause: '<path d="M9 5v14m6-14v14"/>',
  play: '<path d="m8 5 12 7-12 7V5Z"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  check: '<path d="m5 12 4 4L19 6"/>',
  text: '<path d="M6 4h8l4 4v12H6zM14 4v5h4M9 13h6m-6 4h6"/>'
};

function icon(name) {
  return `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${glyphs[name] || ""}</svg>`;
}

const app = document.querySelector("#app");
const toast = document.querySelector("#toast");
const tg = window.Telegram?.WebApp;
const initData = tg?.initData || "";
const isDemo = !initData;
const nav = [
  ["overview", "Обзор", "grid"], ["offers", "Лоты", "layers"],
  ["filters", "Фильтры", "sliders"], ["profiles", "Профили", "user"]
];
const origins = {self_registration: "Саморегистрация", personal: "Личный", autoreg: "Авторегистрация"};
const markets = {lzt: "LZT", tronaccs: "TronAccs"};
const pageNames = Object.fromEntries(nav.map(([key, label]) => [key, label]));
const number = new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 2});
let view = "overview";
let data = null;
let balance = {alias: null, value: null, error: ""};
let offerFilter = "all";
let search = "";
let scanning = false;
let noticeTimer;
let bootError = "";

const demoRules = {
  enabled: true, countries: ["US", "KZ"], origins: ["self_registration", "personal"],
  sellers: [], keywords: [], price_min: 0, price_max: 4500, min_profit: 1000, fee: 500,
  extra: 0, interval: 60, comparables: 3, alerts: 4, only_profitable: false
};

function demoLot(id, country, title, price, net, proposed, minimum, delivery) {
  return {
    lot: {id, country, title, cents: price, origin: "self_registration", delivery},
    quote: {net, proposed, minimum, count: proposed ? 5 : 1},
    interest: net === null ? "не рассчитано" : net >= 1000 ? "проходит порог" : "ниже порога прибыли"
  };
}

const demoOffers = [
  demoLot(120341986, "US", "Telegram США · вход по коду", 1550, 2130, 3874, 3150, "код"),
  demoLot(120341984, "KZ", "Telegram Казахстан · ручная регистрация", 2200, 1810, 4221, 3960, "код"),
  demoLot(120341980, "US", "Telegram США · от 30 дней", 1800, 1230, 3190, 2700, "файлы"),
  demoLot(120341976, "KZ", "Telegram +7 · Казахстан", 3400, -315, 3248, 3100, "код"),
  demoLot(120341968, "US", "Telegram +1 · США", 2000, null, null, null, "")
];
const demoProfiles = [
  {alias: "MAIN", label: "Основной профиль", connected: true},
  {alias: "SECOND", label: "Резервный профиль", connected: false}
];
const demoByProfile = new Map([
  ["MAIN", {rules: structuredClone(demoRules), offers: structuredClone(demoOffers)}]
]);
let demoActive = "MAIN";

function demoState() {
  const active = demoByProfile.get(demoActive);
  return {active: demoActive, profiles: demoProfiles, rules: active.rules, offers: active.offers, last_error: ""};
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, char => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[char]);
}
const esc = escapeHtml;
function rub(value, signed = false) {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return `${signed && value > 0 ? "+" : ""}${number.format(value / 100)} ₽`;
}
function telegramCategory() {
  return !data?.rules?.category || data.rules.category === "telegram";
}
function sourceName(lot) {
  return origins[lot.origin] || "Происхождение уточняется";
}
function logo(extra = "") {
  return `<button class="brand ${extra}" type="button" data-view="overview"><img src="/assets/logo.png" width="42" height="42" alt=""><span>LolzMonitor<small>LZT · TronAccs</small></span></button>`;
}
function navLinks() {
  return nav.map(([key, label, symbol]) =>
    `<button type="button" class="nav-button" data-view="${key}" ${view === key ? 'aria-current="page"' : ""}>${icon(symbol)}${label}</button>`
  ).join("");
}
function button(label, symbol, attrs, kind = "") {
  return `<button type="button" class="btn ${kind}" ${attrs}>${icon(symbol)}${label}</button>`;
}
function activeProfile() {
  return data?.profiles.find(x => x.alias === data.active);
}
function isTron() {
  return activeProfile()?.market === "tronaccs";
}
function marketLabel(profile = activeProfile()) {
  return markets[profile?.market || "lzt"];
}
function profileLabel() {
  return activeProfile()?.label || activeProfile()?.alias || "Подключить профиль";
}
function aside() {
  const profile = activeProfile();
  const initials = (profile?.alias || "LZ").slice(0, 2);
  return `<aside class="sidebar">${logo()}<nav class="sidenav" aria-label="Разделы">${navLinks()}</nav>
    <button class="profile-button" type="button" data-view="profiles"><span class="avatar">${esc(initials)}</span><span><b>${esc(profileLabel())}</b><small>${profile ? esc(marketLabel(profile)) : "Профили"}</small></span>${icon("next")}</button></aside>`;
}
function topbar() {
  const rules = data?.rules;
  return `<header class="topbar"><span class="topbar-title">${pageNames[view]}</span>${logo("mobile-brand")}
    <div class="topbar-right">${isDemo ? '<span class="tag demo-tag">Демо</span>' : ""}
    <span class="state-pill ${rules?.enabled ? "is-on" : ""}">${rules?.enabled ? "Мониторинг активен" : "Мониторинг на паузе"}</span></div></header>`;
}
function scanner() {
  return button(scanning ? "Проверяем…" : "Проверить лоты", "scan", `data-action="scan" ${scanning ? "disabled" : ""}`, `primary ${scanning ? "is-loading" : ""}`);
}
function stat(label, value, meta, symbol) {
  return `<article class="stat"><span class="stat-icon">${icon(symbol)}</span><div><p class="stat-label">${label}</p><p class="stat-value num">${esc(value)}</p><p class="stat-sub">${esc(meta)}</p></div></article>`;
}
function list(items) {
  if (!items.length) return '<p class="empty">Подходящих лотов пока нет. Измени фильтры или запусти проверку.</p>';
  return `<div class="offer-list">${items.map(({lot, quote}) => {
    const direction = quote.net > 0 ? "good" : quote.net < 0 ? "loss" : "";
    return `<button class="offer-row ${isTron() ? "single-price" : ""}" type="button" data-lot="${esc(lot.id)}" aria-label="${esc(lot.title)}">
      <span class="offer-identity"><span class="country-chip">${esc(lot.country || (data.category_label || "").slice(0, 3))}</span><span>
      <span class="offer-title">${esc(lot.title)}</span><span class="offer-meta">#${esc(lot.id)}${isTron() ? "" : ` · ${esc(lot.delivery || "Формат уточняется")}`}</span></span></span>
      <span class="offer-column"><b class="num">${esc(rub(lot.cents))}</b><small>Цена лота</small></span>
      ${isTron() ? "" : `<span class="offer-column ${direction}"><b class="num">${esc(rub(quote.net, true))}</b><small>Прибыль</small></span>`}${icon("next")}</button>`;
  }).join("")}</div>`;
}
function facts(rows) {
  return `<dl class="card-facts">${rows.map(([key, value]) => `<div><dt>${esc(key)}</dt><dd>${esc(value)}</dd></div>`).join("")}</dl>`;
}
function overview() {
  const rules = data.rules;
  const profitable = rules ? data.offers.filter(x => Number.isFinite(x.quote.net) && x.quote.net >= rules.min_profit).length : 0;
  const rate = rules ? `${rules.interval} сек` : "Подключи профиль площадки";
  const active = activeProfile();
  const countryLabel = rules?.countries.join(", ") || (rules ? "Все" : "—");
  const scope = telegramCategory() ? `Страны: ${countryLabel}` : data.category_label;
  const market = active ? marketLabel(active) : "LZT и TronAccs";
  return `<section class="hero"><div class="hero-body"><h1>Мониторинг<br><span>${esc(market)}</span></h1>
    <p class="hero-meta">${icon("antenna")}${rules ? `${esc(scope)} <span>·</span> Интервал ${rate}` : rate}</p>
    <div class="hero-actions">${active ? scanner() : button("Подключить профиль", "plus", 'data-view="profiles"', "primary")}
    ${button("Фильтры", "sliders", 'data-view="filters"', "ghost")}</div></div></section>
    <div class="stats">
      ${stat(active ? `Баланс ${market}` : "Баланс", rub(balance.value), balance.error || active?.alias || "Выбери профиль", "wallet")}
      ${stat("Лоты в истории", String(data.offers.length), "В текущей выборке", "layers")}
      ${isTron() ? stat("Категория", data.category_label, "TronAccs", "chart") :
        stat("Выше порога", String(profitable), rules ? `От ${rub(rules.min_profit)} прибыли` : "Прибыль после сборов", "chart")}
    </div>
    <div class="dashboard-grid"><section class="card"><div class="section-head"><h2>Последние лоты</h2><button class="link" data-view="offers">Все лоты ${icon("next")}</button></div>${list(data.offers.slice(0, 5))}</section>
    <section class="card radar-card"><h2>Фильтры мониторинга</h2>
      ${facts([telegramCategory() ? ["Страны", countryLabel] : ["Категория", data.category_label], ["Цена закупки до", rub(rules?.price_max)],
        ...(isTron() ? [] : [["Минимальная прибыль", rub(rules?.min_profit)]]), ["Обновление", rules ? `Каждые ${rules.interval} сек` : "—"]])}
      ${button(rules?.enabled ? "Пауза мониторинга" : "Включить мониторинг", rules?.enabled ? "pause" : "play", 'data-action="toggle"', "ghost compact")}
      ${data.last_error ? `<p class="monitor-error">${esc(data.last_error)}</p>` : ""}
    </section></div>`;
}
function sectionBanner(title, copy, actions = "") {
  return `<section class="section-banner"><div><h1>${title}</h1><p>${esc(copy)}</p></div>${actions}</section>`;
}
function filteredOffers() {
  const needle = search.toLocaleLowerCase("ru");
  return data.offers.filter(({lot, quote}) => {
    const byText = !needle || [lot.title, lot.id, lot.country].some(value => String(value).toLocaleLowerCase("ru").includes(needle));
    const byCategory = isTron() || offerFilter === "all" ||
      (offerFilter === "profit" && Number.isFinite(quote.net) && quote.net >= (data.rules?.min_profit ?? 0)) ||
      (offerFilter === "unknown" && quote.net == null);
    return byText && byCategory;
  });
}
function offers() {
  const tabs = isTron() ? [] : [["all", "Все"], ["profit", "С прибылью"], ["unknown", "Без оценки"]];
  return `${sectionBanner("Лоты", "Объявления по фильтрам выбранного профиля.", data.active ? scanner() : "")}
    <section class="card"><div class="toolbar"><input id="lot-search" class="search" type="search" placeholder="Название, ID или страна" aria-label="Поиск по лотам" value="${esc(search)}">
    ${tabs.length ? `<div class="tabs" aria-label="Фильтр истории">${tabs.map(([key, label]) => `<button type="button" data-offer-filter="${key}" aria-pressed="${offerFilter === key}">${label}</button>`).join("")}</div>` : ""}</div>
    <div id="all-offers">${list(filteredOffers())}</div></section>`;
}
function rubInput(value) {
  return value == null ? "" : String(value / 100).replace(".", ",");
}
function field(key, label, value, help = "", numeric = false) {
  return `<div class="field"><label for="f-${key}">${label}</label><input id="f-${key}" name="${key}" ${numeric ? 'inputmode="decimal"' : ""} maxlength="250" value="${esc(value)}">${help ? `<small>${help}</small>` : ""}</div>`;
}
function formCard(title, symbol, fields) {
  return `<section class="card form-card"><div class="card-header">${icon(symbol)}<h2>${title}</h2></div><div class="form-fields">${fields}</div></section>`;
}
function filtersPage() {
  const r = data.rules;
  const header = sectionBanner("Фильтры", r ? `${marketLabel()} · ${data.category_label || "Telegram"}` : "Сначала подключи профиль площадки.");
  if (!r) return header;
  const tron = isTron();
  const minMax = `<div class="field-row">${field("price_min", "Закупка от, ₽", rubInput(r.price_min), "", true)}
      ${field("price_max", "Закупка до, ₽", rubInput(r.price_max), "", true)}</div>`;
  return `${header}<form id="filters-form"><div class="form-grid">
    ${formCard("Поиск лотов", "sliders", (telegramCategory() ? field("countries", "Страны", r.countries.join(", ") || (tron ? "*" : ""), tron ? "Коды стран через запятую. * для всех стран." : "Коды через запятую, например US, KZ.") : "") +
       (tron ? "" : field("origins", "Происхождение", r.origins.join(", "), (telegramCategory() ? "self_registration, personal, autoreg" : "personal, autoreg"))) +
       field("sellers", "ID продавцов", r.sellers.join(", ") || "*", "* для всех продавцов.") +
       field("keywords", "Слова в названии", r.keywords.join(", ") || "*", "* для поиска без ключевых слов."))}
    ${formCard(tron ? "Цена с комиссией" : "Цена и прибыль", "chart", minMax + (tron ? "" :
       field("min_profit", "Минимальная прибыль, ₽", rubInput(r.min_profit), "", true) +
       field("fee", "Сбор с продажи, %", rubInput(r.fee), "Укажи свою ставку для расчёта чистой прибыли.", true) +
       field("extra", "Дополнительные расходы, ₽", rubInput(r.extra), "", true)))}
    ${formCard("Уведомления", "antenna", field("interval", "Интервал, сек", r.interval, "От 30 до 3600 секунд.", true) +
       field("alerts", "Уведомлений за проверку", r.alerts, "От 1 до 10.", true))}
    ${tron ? "" : formCard("Сравнение цен", "layers", field("comparables", "Минимум похожих лотов", r.comparables, "Предложения разных продавцов, от 2 до 10.", true) +
       `<label class="toggle-row"><span>Только с расчётной прибылью</span><input name="only_profitable" type="checkbox" ${r.only_profitable ? "checked" : ""}></label>`)}
    </div><div class="form-bottom"><button class="btn primary" type="submit">${icon("check")}Сохранить</button><p class="form-error" id="form-error" role="alert"></p></div>
    </form>`;
}
function profiles() {
  const rows = data.profiles.map(profile => {
    const selected = profile.alias === data.active;
    const action = selected ? '<span class="tag">Выбран</span>' : button(
      profile.connected ? "Выбрать" : "Подключить",
      profile.connected ? "next" : "plus", `data-action="profile" data-alias="${esc(profile.alias)}"`,
      profile.connected ? "compact" : "compact primary"
    );
    return `<article class="card profile-row"><div class="profile-row-main"><span class="avatar">${esc(profile.alias.slice(0, 2))}</span><div><b>${esc(profile.label || profile.alias)}</b><small>${esc(marketLabel(profile))} · ${esc(profile.connected ? profile.alias : "Профиль из настроек запуска")}</small></div></div>${action}</article>`;
  });
  const addButtons = `<div class="profile-add">${button("LZT", "plus", 'data-action="add-profile" data-market="lzt"', "primary compact")}
    ${button("TronAccs", "plus", 'data-action="add-profile" data-market="tronaccs"', "primary compact")}</div>`;
  return `${sectionBanner("Профили", "Добавь площадку по API-токену.", addButtons)}
    ${data.active ? `<section class="card profile-row side-note balance-row"><p>Баланс ${esc(profileLabel())} · <strong>${esc(rub(balance.value))}</strong>${balance.error ? `<br>${esc(balance.error)}` : ""}</p>
      <div class="profile-add">${button("Обновить", "scan", 'data-action="balance"', "ghost compact")}${button("Мои объявления", "layers", 'data-action="own"', "ghost compact")}</div></section>` : ""}
    <div class="profile-list">${rows.join("") || '<div class="card empty">Профилей пока нет.</div>'}</div>
    ${isDemo ? '<p class="side-note">В Telegram здесь будут профили, которые ты подключил в боте.</p>' : ""}`;
}

function render() {
  if (!data) {
    const description = bootError ? `<div class="error-box"><h2>Панель не открылась</h2><p>${esc(bootError)}</p>${button("Повторить", "scan", 'data-action="reload"', "primary")}</div>` : "<p>Загружаем панель мониторинга…</p>";
    app.innerHTML = `<main class="boot"><img src="/assets/logo.png" width="58" height="58" alt=""><h1>LolzMonitor</h1>${description}</main>`;
    return;
  }
  const pages = {overview, offers, filters: filtersPage, profiles};
  app.innerHTML = `<div class="page-shell">${aside()}<main class="workspace">${topbar()}${pages[view]()}</main>
    <nav class="mobile-nav" aria-label="Разделы">${navLinks()}</nav></div><dialog class="detail-dialog" id="detail"></dialog>`;
}
function notice(message) {
  clearTimeout(noticeTimer);
  toast.hidden = false;
  toast.textContent = message;
  noticeTimer = setTimeout(() => { toast.hidden = true; }, 4000);
}
function navigate(key) {
  if (!pageNames[key]) return;
  view = key;
  render();
  window.scrollTo(0, 0);
}
async function request(path, body) {
  const response = await fetch(`/api/${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers: {"X-Telegram-Init-Data": initData, ...(body === undefined ? {} : {"Content-Type": "application/json"})},
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store"
  });
  const result = await response.json().catch(() => null);
  if (!response.ok || !result) {
    const error = new Error(result?.error || "Не удалось связаться с сервером.");
    error.status = response.status;
    throw error;
  }
  return result;
}
async function loadBalance() {
  const alias = data?.active;
  if (!alias) return;
  let next;
  try {
    next = isDemo ? {alias, value: alias === "MAIN" ? 124850 : 32550, error: ""} : await request("balance");
  } catch (error) {
    next = {alias, value: null, error: error.message};
  }
  if (data?.active !== alias || next.alias !== alias) return;
  balance = next;
  if (!document.querySelector("#detail[open]") && view !== "filters") render();
}
async function refresh() {
  try {
    data = isDemo ? demoState() : await request("state");
    bootError = "";
    if (balance.alias !== data.active) balance = {alias: null, value: null, error: ""};
    render();
    void loadBalance();
  } catch (error) {
    if (data) notice(error.message);
    else { bootError = error.message; render(); }
  }
}

function showLot(id) {
  const entry = data?.offers.find(item => String(item.lot.id) === id);
  if (!entry) return;
  const {lot, quote} = entry;
  const tron = isTron();
  const dialog = document.querySelector("#detail");
  dialog.innerHTML = `<div class="detail-header"><div><h2>${esc(lot.title)}</h2><p>${esc(lot.country || data.category_label || "Telegram")} · #${esc(lot.id)} · ${esc(tron ? marketLabel() : sourceName(lot))}</p></div>
    <button type="button" class="close" data-action="close" aria-label="Закрыть">${icon("close")}</button></div>
    <div class="detail-body">
      ${facts(tron ? [["Цена с комиссией", rub(lot.cents)]] : [["Цена лота", rub(lot.cents)], ["Минимум среди аналогов", rub(quote.minimum)], ["Оценка выставления", rub(quote.proposed)],
        ["Расчётная прибыль", rub(quote.net, true)], ["Похожие предложения", String(quote.count)], ["Формат выдачи", lot.delivery || "Уточнить"]])}
      <div class="detail-actions">${button(`Открыть на ${marketLabel()}`, "route", `data-action="open" data-id="${esc(lot.id)}"`, "primary")}
        ${tron ? "" : button("Черновик", "text", `data-action="draft" data-id="${esc(lot.id)}"`, "ghost")}</div>
      <p class="draft" id="draft-text" hidden></p>
    </div>`;
  dialog.showModal();
}
async function showOwn(target) {
  if (isDemo) return notice("Объявления доступны внутри Telegram.");
  const alias = data.active;
  const dialog = document.querySelector("#detail");
  const after = target.dataset.after;
  const params = new URLSearchParams({alias});
  if (after) params.set("after", after);
  target.disabled = true;
  const header = `<div class="detail-header"><div><h2>Мои объявления</h2><p>${esc(marketLabel())} · ${esc(profileLabel())}</p></div>
    <button type="button" class="close" data-action="close" aria-label="Закрыть">${icon("close")}</button></div>`;
  if (!dialog.open) {
    dialog.innerHTML = `${header}<p class="empty">Загружаем объявления…</p>`;
    dialog.showModal();
  }
  try {
    const result = await request(`own?${params}`);
    if (data.active !== alias || result.alias !== alias || !dialog.open || !target.isConnected) return;
    const rows = result.items.map(lot => `
      <button type="button" class="offer-row single-price" data-action="open" data-id="${esc(lot.id)}">
        <span class="offer-identity"><span><span class="offer-title">${esc(lot.title)}</span>
        <span class="offer-meta">#${esc(lot.id)} · ${esc(lot.category)} · ${esc(lot.status)}</span></span></span>
        <span class="offer-column"><b class="num">${esc(lot.price)}</b></span>${icon("route")}
      </button>`).join("");
    dialog.innerHTML = `${header}<div class="detail-body">${rows || '<p class="empty">На этой странице объявлений нет.</p>'}
      <div class="detail-actions">${after ? button("К началу", "scan", 'data-action="own"', "ghost") : ""}
      ${result.after ? button("Дальше", "next", `data-action="own" data-after="${esc(result.after)}"`, "primary") : ""}</div></div>`;
  } catch (error) {
    if (dialog.open && target.isConnected) {
      dialog.innerHTML = `${header}<div class="detail-body"><p class="empty">${esc(error.message)}</p>
        ${button("Повторить", "scan", 'data-action="own"', "ghost")}</div>`;
    }
  } finally { target.disabled = false; }
}
async function action(key, target) {
  if (key === "reload") return refresh();
  if (key === "close") return document.querySelector("#detail")?.close();
  if (key === "add-profile") {
    const username = data?.bot_username;
    if (isDemo || !/^[A-Za-z0-9_]{5,32}$/.test(username || "")) {
      return notice("В чате бота открой «Профили» и выбери площадку.");
    }
    const start = target.dataset.market === "tronaccs" ? "add_tron" : "add_lzt";
    return tg.openTelegramLink(`https://t.me/${username}?start=${start}`);
  }
  if (key === "own") return showOwn(target);
  if (key === "balance") { await loadBalance(); return notice(balance.error || "Баланс обновлён."); }
  if (key === "open") {
    if (isDemo) return notice("Открытие реальных лотов доступно внутри Telegram.");
    const id = target.dataset.id;
    if (!/^\d{1,16}$/.test(id)) return;
    const url = isTron() ? `https://tronaccs.market/telegram/${id}` : `https://lzt.market/${id}`;
    if (tg?.openLink) tg.openLink(url);
    else window.open(url, "_blank", "noopener,noreferrer");
    return;
  }
  if (key === "draft") {
    const entry = data.offers.find(item => String(item.lot.id) === target.dataset.id);
    const draft = document.querySelector("#draft-text");
    if (!entry || !draft) return;
    target.disabled = true;
    try {
      draft.hidden = false;
      draft.textContent = isDemo ? `Telegram · ${entry.lot.country}\nПроисхождение по объявлению — ${sourceName(entry.lot).toLowerCase()}. Формат выдачи — ${entry.lot.delivery || "уточнить"}. Гарантию уточнить перед публикацией.`
        : (await request("draft", {id: entry.lot.id})).text;
    } catch (error) {
      draft.textContent = error.message;
    } finally { target.disabled = false; }
    return;
  }
  if (!data?.active && key !== "profile") { navigate("profiles"); notice("Сначала подключи профиль площадки."); return; }
  if (key === "profile") {
    target.disabled = true;
    try {
      if (isDemo) {
        const profile = demoProfiles.find(x => x.alias === target.dataset.alias);
        if (!profile) return;
        profile.connected = true;
        demoActive = profile.alias;
        if (!demoByProfile.has(demoActive)) {
          demoByProfile.set(demoActive, {rules: {...structuredClone(demoRules), enabled: false}, offers: []});
        }
      } else {
        await request("profile", {alias: target.dataset.alias});
      }
      await refresh();
      notice("Профиль выбран.");
    } finally { target.disabled = false; }
  } else if (key === "toggle") {
    target.disabled = true;
    try {
      const enabled = !data.rules.enabled;
      if (isDemo) demoState().rules.enabled = enabled;
      else await request("monitor", {enabled, alias: data.active});
      await refresh();
      notice(enabled ? "Мониторинг включён." : "Мониторинг на паузе.");
    } finally { target.disabled = false; }
  } else if (key === "scan" && !scanning) {
    scanning = true;
    render();
    try {
      const result = isDemo ? {found: data.offers.length, added: 0} : await request("scan", {alias: data.active});
      await refresh();
      notice(`Подходящих лотов: ${result.found}. Добавлено: ${result.added}.`);
    } finally { scanning = false; render(); }
  }
}

function readRules(form) {
  const data = Object.fromEntries(new FormData(form).entries());
  if (form.elements.only_profitable) {
    data.only_profitable = form.elements.only_profitable.checked ? "да" : "нет";
  }
  return data;
}
function demoUpdateRules(values) {
  const valuesCopy = {...demoState().rules};
  for (const key of ["countries", "origins", "sellers", "keywords"]) {
    if (values[key] === "*") valuesCopy[key] = [];
    else valuesCopy[key] = values[key].split(",").map(x => x.trim()).filter(Boolean);
  }
  valuesCopy.countries = [...new Set(valuesCopy.countries.map(x => x.toUpperCase()))];
  if (!valuesCopy.countries.length || valuesCopy.countries.length > 5 || valuesCopy.countries.some(x => !/^[A-Z]{2}$/.test(x))) {
    throw new Error("Укажи от одного до пяти кодов стран, например US, KZ.");
  }
  if (!valuesCopy.origins.length || valuesCopy.origins.some(x => !Object.hasOwn(origins, x))) throw new Error("Укажи допустимое происхождение.");
  for (const key of ["price_min", "price_max", "min_profit", "fee", "extra", "interval", "comparables", "alerts"]) {
    const value = values[key].trim().replace(",", ".");
    if (key === "fee" && value === "") { valuesCopy[key] = null; continue; }
    const n = Number(value);
    if (!value || !Number.isFinite(n) || n < 0) throw new Error("Проверь числовые поля.");
    valuesCopy[key] = ["interval", "comparables", "alerts"].includes(key) ? n : Math.round(n * 100);
  }
  if (valuesCopy.price_max < Math.max(1, valuesCopy.price_min)) throw new Error("Проверь диапазон цены закупки.");
  const limits = {interval: [30, 3600], comparables: [2, 10], alerts: [1, 10]};
  if (Object.entries(limits).some(([k, [lo, hi]]) => !Number.isInteger(valuesCopy[k]) || valuesCopy[k] < lo || valuesCopy[k] > hi)) {
    throw new Error("Проверь интервал, число аналогов и лимит уведомлений.");
  }
  if (valuesCopy.fee > 10000) throw new Error("Сбор должен быть от 0 до 100%.");
  valuesCopy.only_profitable = values.only_profitable === "да";
  if (valuesCopy.only_profitable && valuesCopy.fee == null) throw new Error("Укажи ставку сбора для фильтра по прибыли.");
  demoByProfile.get(demoActive).rules = valuesCopy;
}
app.addEventListener("click", event => {
  const button = event.target.closest("button");
  if (!button) return;
  if (button.dataset.view) return navigate(button.dataset.view);
  if (button.dataset.lot) return showLot(button.dataset.lot);
  if (button.dataset.offerFilter) {
    offerFilter = button.dataset.offerFilter;
    document.querySelectorAll("[data-offer-filter]").forEach(tab => tab.setAttribute("aria-pressed", String(tab === button)));
    document.querySelector("#all-offers").innerHTML = list(filteredOffers());
  }
  if (button.dataset.action) void action(button.dataset.action, button).catch(error => notice(error.message));
});
app.addEventListener("input", event => {
  if (event.target.id !== "lot-search") return;
  search = event.target.value;
  document.querySelector("#all-offers").innerHTML = list(filteredOffers());
});
app.addEventListener("submit", async event => {
  if (event.target.id !== "filters-form") return;
  event.preventDefault();
  const form = event.target;
  const submit = form.querySelector('button[type="submit"]');
  const errorBox = form.querySelector("#form-error");
  submit.disabled = true;
  errorBox.textContent = "";
  try {
    const values = readRules(form);
    if (isDemo) demoUpdateRules(values);
    else await request("rules", {alias: data.active, category: data.rules.category, values});
    await refresh();
    notice("Фильтры сохранены.");
  } catch (error) {
    errorBox.textContent = error.message;
  } finally { submit.disabled = false; }
});

async function syncHistory() {
  const viewAtStart = view;
  if (!data || scanning || document.hidden || !["overview", "offers"].includes(view) ||
      document.querySelector("#detail[open]") || document.activeElement?.id === "lot-search") return;
  try {
    const next = await request("state");
    if (view !== viewAtStart || scanning || document.querySelector("#detail[open]") ||
        document.activeElement?.id === "lot-search") return;
    if (JSON.stringify(data) === JSON.stringify(next)) return;
    const profileChanged = data.active !== next.active;
    data = next;
    if (profileChanged) balance = {alias: null, value: null, error: ""};
    render();
    if (profileChanged) void loadBalance();
  } catch (error) {
    if (error.status !== 401 && error.status !== 403) return;
    clearInterval(historyTimer);
    if (!document.hidden) notice(error.message);
  }
}

let historyTimer;
if (initData && tg) {
  tg.ready();
  tg.expand();
  if (tg.isVersionAtLeast?.("6.1")) tg.setHeaderColor("#141412");
  historyTimer = setInterval(syncHistory, 30_000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && view === "profiles") void refresh();
  });
}
void refresh();
