import { element, store, stored, warn } from "./dom.js";

export const readingKey = "club-reading-v1";
const READING_KINDS = { portfolio: "Дополнительное образование", program: "Программа ДПО", news: "Новость", change: "Изменение в праве", podcast: "Подкаст", event: "Событие", merch: "Мерч" };
const KIND_ALIASES = { dpo: "program", podcasts: "podcast", events: "event", changes: "change" };
const savedDate = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "long", year: "numeric", timeZone: "Europe/Moscow" });
let removedReading = null;

export function reading(strict = false) {
  try {
    const parsed = JSON.parse(stored(readingKey, '{"saved":[],"recent":[],"read":[]}'));
    const prefixes = { change: "changes", program: "dpo", portfolio: "portfolio", podcast: "podcasts", event: "events", news: "news", merch: "merch" };
    const clean = values => [...new Map((Array.isArray(values) ? values : []).filter(item => item && Object.hasOwn(prefixes, item.kind) && /^[\w-]{1,200}$/.test(item.id) && typeof item.title === "string" && item.title.trim() && item.title.length <= 1000 && item.path === "/" + prefixes[item.kind] + "/" + item.id && Number.isFinite(item.at) && item.at > 0).map(item => [item.path, item])).values()];
    return { saved: clean(parsed.saved).slice(0, 200), recent: clean(parsed.recent).slice(0, 12), read: Array.isArray(parsed.read) ? parsed.read.filter(value => /^\/changes\/[\w-]{1,200}$/.test(value)).slice(0, 500) : [] };
  } catch { if (strict) throw new Error("Сохраненные материалы повреждены. Очистите данные сайта в настройках браузера и обновите страницу."); return { saved: [], recent: [], read: [] }; }
}

function emptyState(title) {
  const box = element("div", undefined, { class: "site-empty", role: "status" });
  box.append(element("p", title, { class: "site-empty__title" }));
  return box;
}

function readingRow(item, removable, url) {
  const row = element("div", undefined, { class: "site-reading-row" });
  const meta = [READING_KINDS[item.kind], item.at ? (removable ? "сохранено " : "открыто ") + savedDate.format(item.at).replace(" г.", "") : ""].filter(Boolean).join(" · ");
  const text = element("div", undefined, { class: "site-reading-row__text" });
  if (meta) text.append(element("span", meta, { class: "site-reading-row__meta" }));
  text.append(element("a", item.title, { href: url(item.path), class: "site-reading-item" }));
  row.append(text);
  if (removable) row.append(element("button", "Убрать", { class: "lux-link", "data-action": "remove-saved", "data-href": item.path, "aria-label": "Убрать «" + item.title + "»" }));
  return row;
}

export function renderReading(url) {
  const data = reading();
  document.querySelectorAll("[data-action='save']").forEach(button => {
    const on = data.saved.some(item => item.path === button.dataset.href);
    button.setAttribute("aria-pressed", String(on));
    button.textContent = on ? "Сохранено" : "Сохранить";
  });
  document.querySelectorAll("[data-action='mark-read']").forEach(button => {
    const on = data.read.includes(button.dataset.href);
    button.setAttribute("aria-pressed", String(on));
    button.textContent = on ? "Прочитано" : "Отметить прочитанным";
  });
  document.querySelectorAll("[data-reading-filters]").forEach(filters => { filters.hidden = !data.saved.length; });
  document.querySelectorAll("[data-action='clear-reading']").forEach(button => { button.hidden = !data.recent.length; });
  document.querySelectorAll("[data-reading-list]").forEach(list => {
    list.replaceChildren();
    const kind = document.querySelector("[data-reading-kind]")?.value;
    const query = (document.querySelector("[data-reading-search]")?.value || "").toLocaleLowerCase("ru").replace(/ё/g, "е").trim();
    const items = list.dataset.readingList === "recent" ? data.recent.slice(0, 4) : data.saved.filter(item => (!kind || item.kind === kind) && item.title.toLocaleLowerCase("ru").replace(/ё/g, "е").includes(query));
    if (!items.length) list.append(emptyState(list.dataset.readingList === "saved" ? (data.saved.length ? "По выбранным условиям ничего не найдено" : "Сохраненных материалов пока нет") : "История чтения пуста"));
    for (const item of items) list.append(readingRow(item, list.dataset.readingList === "saved", url));
  });
  document.querySelectorAll("[data-reading-path]").forEach(article => { article.hidden = !!document.querySelector("[data-unread-filter]")?.checked && data.read.includes(article.dataset.readingPath); });
}

function writeReading(data, url) {
  store(readingKey, JSON.stringify(data));
  renderReading(url);
}

export function recordRecentReading(path) {
  const recent = document.querySelector("[data-reading-title]");
  if (!recent) return;
  try {
    const data = reading(true);
    data.recent = [{ kind: KIND_ALIASES[recent.dataset.readingKind] || recent.dataset.readingKind, id: path.split("/").pop(), title: recent.dataset.readingTitle, path, at: Date.now() }, ...data.recent.filter(item => item.path !== path)].slice(0, 12);
    store(readingKey, JSON.stringify(data));
  } catch (error) { warn(error.message); }
}

export function handleReadingAction(action, target, url) {
  if (action === "save") {
    const data = reading(true);
    const path = target.dataset.href;
    if (data.saved.some(item => item.path === path)) data.saved = data.saved.filter(item => item.path !== path);
    else {
      if (data.saved.length >= 200) throw new Error("Уже сохранено 200 материалов. Удалите один, чтобы добавить новый.");
      const kind = KIND_ALIASES[target.dataset.kind] || target.dataset.kind;
      data.saved.unshift({ path, title: target.dataset.title, kind, id: path.split("/").pop(), at: Date.now() });
    }
    writeReading(data, url);
    return true;
  }
  if (action === "remove-saved") {
    const data = reading(true);
    const removed = data.saved.find(item => item.path === target.dataset.href);
    if (!removed) { renderReading(url); return true; }
    data.saved = data.saved.filter(item => item.path !== target.dataset.href);
    if (!store(readingKey, JSON.stringify(data))) return true;
    removedReading = removed;
    renderReading(url);
    const box = document.querySelector("[data-reading-undo]");
    if (box) { box.hidden = false; box.querySelector("span").textContent = "Удалено: «" + removed.title + "»."; box.querySelector("button").focus(); }
    return true;
  }
  if (action === "undo-reading") {
    const data = reading(true);
    if (!removedReading) return true;
    if (data.saved.length >= 200 && !data.saved.some(item => item.path === removedReading.path)) throw new Error("Уже сохранено 200 материалов. Освободите место, чтобы отменить удаление.");
    if (!data.saved.some(item => item.path === removedReading.path)) data.saved.unshift(removedReading);
    if (!store(readingKey, JSON.stringify(data))) return true;
    removedReading = null;
    renderReading(url);
    document.querySelector("[data-reading-search]")?.focus();
    document.querySelector("[data-reading-undo]").hidden = true;
    return true;
  }
  if (action === "mark-read") {
    const data = reading(true);
    const path = target.dataset.href;
    data.read = data.read.includes(path) ? data.read.filter(value => value !== path) : [path, ...data.read].slice(0, 500);
    writeReading(data, url);
    return true;
  }
  if (action === "clear-reading") {
    const data = reading(true);
    data.recent = [];
    writeReading(data, url);
    return true;
  }
  return false;
}
