export const KOPECKS = 100;
const TOAST_MS = 6000;

export function element(tag, text, attributes = {}) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  return node;
}

export function notice(message, tone = "info") {
  const status = document.querySelector("#toast");
  const alarm = document.querySelector("#toast-error");
  if (!status || !alarm) return;
  clearTimeout(notice.timer);
  status.hidden = alarm.hidden = true;
  if (tone === "error") {
    alarm.querySelector("[data-toast-text]").textContent = message;
    alarm.hidden = false;
    return;
  }
  status.textContent = message;
  status.hidden = false;
  notice.timer = setTimeout(() => { status.hidden = true; }, TOAST_MS);
}

export function warn(message) {
  notice(message, "error");
}

export function stored(key, fallback = null) {
  try { return localStorage.getItem(key) ?? fallback; } catch { return fallback; }
}

export function store(key, value) {
  try { if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, value); return true; }
  catch { warn("Хранилище браузера недоступно. Проверьте настройки приватности."); return false; }
}

export function sessionGet(key) {
  try { return sessionStorage.getItem(key); } catch { return null; }
}

export function sessionSet(key, value) {
  try { sessionStorage.setItem(key, value); } catch {}
}

export function sessionRemove(key) {
  try { sessionStorage.removeItem(key); } catch {}
}

export function safeLink(value, payment = false) {
  try {
    const parsed = new URL(value, location.origin);
    if (!/^https?:$/.test(parsed.protocol) || parsed.username || parsed.password) return null;
    if (payment && parsed.protocol !== "https:") return null;
    return parsed.href;
  } catch { return null; }
}

export function rubles(value) {
  return new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB", minimumFractionDigits: value % 100 ? 2 : 0 }).format(value / 100);
}

export function jsonOrNull(value) {
  try { return JSON.parse(value); } catch { return null; }
}

export function lines(text) {
  return text.split("\n").map(line => line.trim()).filter(Boolean);
}
