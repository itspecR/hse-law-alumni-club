import { prepareDiscovery } from "./discovery.js";
import { hideSkeleton, prepareSkeleton } from "./skeleton.js";
import { focusHeading, focusMark, focusPageStart, restoreFocus } from "./focus.js";
import { clearInvalid, fieldMessage, invalidControl, markInvalid } from "./field-errors.js";
import { closeMenus, dismissLoginHint, restoreLoginHint, toggleMenu } from "./menus.js";
import { focusVision, renderVision } from "./vision.js";

const utf8Encoder = new TextEncoder();
let courseModule = null;
let formatModule = null;

function loadCourse() {
  return (courseModule ||= import("./course.js"));
}

function loadFormat() {
  return (formatModule ||= import("./format.js"));
}

function needsMini(path) {
  if (path === "/tg" || document.body?.dataset.miniEnabled === "true" || window.Telegram?.WebApp?.initData) return true;
  if (matchMedia("(display-mode: standalone)").matches) return true;
  const query = new URLSearchParams(location.search);
  if (query.get("pwa") === "1" || query.get("source") === "pwa" || query.get("site") === "1" || query.has("tgWebAppData")) return true;
  if (location.hash.includes("tgWebAppData")) return true;
  return sessionGet("club_pwa") === "1" || sessionGet("club_telegram_preview") === "1";
}

const base = document.body.dataset.base || "/";
const memberKey = "club_token";
const officeKey = "club_admin_token";
const readingKey = "club-reading-v1";
const KOPECKS = 100;
const TOAST_MS = 6000;
const notNotifiedText = "Заявка сохранена, но сотрудники клуба могли не получить оповещение. Если мы не свяжемся с вами, напишите в поддержку и укажите номер заявки.";

function notNotifiedNote() {
  return element("p", notNotifiedText, { class: "lux-warning" });
}
let pendingCart = 0;
let pendingCheckout = false;
let readingPageSaved = false;
let removedReading = null;

function stored(key, fallback = null) {
  try { return localStorage.getItem(key) ?? fallback; } catch { return fallback; }
}

function store(key, value) {
  try { if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, value); return true; }
  catch { warn("Хранилище браузера недоступно. Проверьте настройки приватности."); return false; }
}

function sessionGet(key) {
  try { return sessionStorage.getItem(key); } catch { return null; }
}

function sessionSet(key, value) {
  try { sessionStorage.setItem(key, value); } catch {}
}

function sessionRemove(key) {
  try { sessionStorage.removeItem(key); } catch {}
}

function clearSensitiveStorage() {
  for (const key of ["club-auth-email", "club-support-access", "club-support-pending"]) sessionRemove(key);
  try {
    for (let index = localStorage.length - 1; index >= 0; index -= 1) {
      const key = localStorage.key(index);
      if (key && (key.startsWith("club_checkout:") || key.startsWith("club_application:") || key.startsWith("pod-pos-"))) localStorage.removeItem(key);
    }
  } catch {}
}

const authEmailKey = "club-auth-email";
const officeWarningsKey = "club-office-warnings";

function rememberWarnings(warnings) {
  try {
    if (Array.isArray(warnings) && warnings.length) sessionStorage.setItem(officeWarningsKey, JSON.stringify(warnings));
    else sessionStorage.removeItem(officeWarningsKey);
  } catch {}
}

function showOfficeWarnings() {
  let warnings = [];
  try {
    warnings = JSON.parse(sessionStorage.getItem(officeWarningsKey) || "[]");
    sessionStorage.removeItem(officeWarningsKey);
  } catch {}
  if (!Array.isArray(warnings) || !warnings.length) return;
  const text = warnings.join(" ");
  const slot = document.querySelector("[data-style-warning]");
  if (slot) { slot.textContent = text; slot.hidden = false; }
  else warn(text);
}

function rememberEmail(value) {
  try { sessionStorage.setItem(authEmailKey, value); } catch {}
}

function prefillEmail() {
  let saved = "";
  try { saved = sessionStorage.getItem(authEmailKey) || ""; } catch {}
  document.querySelectorAll("input[data-auth-email]").forEach(input => { if (!input.value) input.value = saved; });
}

const CONTACT_FIELDS = { contact_fio: me => me.alumni?.fio, contact_email: me => me.alumni?.contacts?.email, contact_phone: me => me.alumni?.contacts?.phone };

async function prefillContacts() {
  const forms = [...document.querySelectorAll("form[data-checkout], form[data-application]")];
  if (!forms.length || !token(false)) return;
  let me;
  try { me = await request("/me"); } catch { return; }
  for (const form of forms) {
    for (const [name, pick] of Object.entries(CONTACT_FIELDS)) {
      const input = form.elements.namedItem(name);
      if (input && !input.value && pick(me)) input.value = pick(me);
    }
  }
}

function showStaffCode(form, email, sent) {
  const step = form.parentElement.querySelector("form[data-staff-code]");
  if (!step) throw new Error("Не удалось открыть ввод кода. Обновите страницу.");
  step.elements.email.value = email;
  if (sent === false) step.querySelector("[data-staff-code-note]").textContent = "Письмо с кодом не отправилось. Попросите код у администратора сайта.";
  form.hidden = true;
  step.hidden = false;
  step.querySelector("input[name=code]").focus();
}

function url(path) {
  return base + path.replace(/^\//, "");
}

function currentPath() {
  return document.querySelector("#page")?.dataset.path || "/";
}

function token(office = currentPath().startsWith("/admin")) {
  return stored(office ? officeKey : memberKey);
}

function cartSession() {
  const key = stored("club_cart") || crypto.randomUUID();
  if (!store("club_cart", key)) throw new Error("Для корзины нужен доступ к хранилищу браузера. Разрешите его в настройках.");
  return key;
}

function notice(message, tone = "info") {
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

function warn(message) {
  notice(message, "error");
}

function safeLink(value, payment = false) {
  try {
    const parsed = new URL(value, location.origin);
    if (!/^https?:$/.test(parsed.protocol) || parsed.username || parsed.password) return null;
    if (payment && parsed.protocol !== "https:") return null;
    return parsed.href;
  } catch { return null; }
}

async function request(path, method = "GET", body, extra = {}) {
  if (!navigator.onLine && method !== "GET") throw new Error("Нет подключения к интернету. Подключитесь и повторите.");
  const headers = { accept: "application/json", ...extra };
  const session = token();
  if (session) headers.authorization = `Bearer ${session}`;
  if (path === "/cart" || path === "/orders") headers["x-cart-session"] = cartSession();
  if (body !== undefined && !(body instanceof FormData)) headers["content-type"] = "application/json";
  let response;
  try {
    response = await fetch(url("api" + path), { method, headers, body: body === undefined ? undefined : body instanceof FormData ? body : JSON.stringify(body) });
  } catch { throw new Error("Нет соединения с сервером. Проверьте интернет и повторите."); }
  let data;
  try { data = await response.json(); } catch { throw new Error("Не удалось получить ответ. Попробуйте позже."); }
  if (!response.ok) {
    if (response.status === 401 && session) {
      store(currentPath().startsWith("/admin") ? officeKey : memberKey, null);
      warn("Сессия завершилась. Войдите снова.");
      if (currentPath().startsWith("/admin") || currentPath().startsWith("/lk")) void refresh();
    }
    const failure = new Error(data.error || "Не удалось выполнить действие. Попробуйте позже.");
    failure.field = data.field;
    throw failure;
  }
  return data;
}

function element(tag, text, attributes = {}) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  return node;
}

async function copyText(text, trigger) {
  try {
    await navigator.clipboard.writeText(text);
    notice("Скопировано.");
  } catch {
    const dialog = document.querySelector("#site-dialog");
    const content = document.querySelector("#dialog-content");
    const field = element("input", undefined, { type: "text", value: text, readonly: "", "aria-label": "Текст для копирования" });
    content.replaceChildren(element("h2", "Копирование", { id: "dialog-title" }), element("p", "Браузер запретил автоматическое копирование. Скопируйте выделенный текст вручную."), field);
    dialog.addEventListener("close", () => { content.replaceChildren(); trigger.focus(); }, { once: true });
    dialog.showModal();
    field.focus();
    field.select();
  }
}

const CONFIRM_FALLBACK = "Подтвердить";

function confirmLabel(target) {
  if (target.dataset.confirmLabel) return target.dataset.confirmLabel;
  const button = target.tagName === "FORM" ? target.querySelector("button[type='submit'],button:not([type])") : target;
  return button?.textContent.trim() || CONFIRM_FALLBACK;
}

function confirmAction(question, label, danger) {
  const dialog = document.querySelector("#site-dialog");
  const content = document.querySelector("#dialog-content");
  const [title, ...details] = question.split(/(?<=\?)\s+/);
  const accept = element("button", label, { type: "button", class: danger ? "lux-btn lux-btn--danger" : "lux-btn", "data-confirm-accept": "" });
  const cancel = element("button", "Отмена", { type: "button", class: "lux-btn lux-btn--ghost" });
  const actions = element("div", undefined, { class: "site-actions dialog-confirm" });
  actions.append(accept, cancel);
  content.replaceChildren(element("h2", title, { id: "dialog-title" }), ...(details.length ? [element("p", details.join(" "))] : []), actions);
  return new Promise(resolve => {
    let accepted = false;
    accept.addEventListener("click", () => { accepted = true; dialog.close(); });
    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("close", () => { content.replaceChildren(); resolve(accepted); }, { once: true });
    dialog.showModal();
    cancel.focus();
  });
}

const PHOTO_TYPES = ["image/jpeg", "image/png", "image/webp"];
const PHOTO_MAX_BYTES = 5 * 1024 * 1024;

async function uploadPhoto(input) {
  const file = input.files[0];
  const field = input.closest("[data-image-field]");
  if (!file) return;
  try {
    if (!PHOTO_TYPES.includes(file.type)) throw new Error("Подойдет фото в формате JPEG, PNG или WebP.");
    if (file.size > PHOTO_MAX_BYTES) throw new Error("Фото больше 5 МБ. Уменьшите его и загрузите снова.");
    const body = new FormData();
    body.append("file", file);
    const saved = await request("/admin/media", "POST", body);
    const value = field.querySelector("[data-image-value]");
    value.value = saved.id;
    value.dispatchEvent(new Event("input", { bubbles: true }));
    const preview = field.querySelector("[data-image-preview]");
    if (preview.src?.startsWith("blob:")) URL.revokeObjectURL(preview.src);
    preview.src = URL.createObjectURL(file);
    preview.hidden = false;
  } catch (error) {
    input.value = "";
    warn(error.message);
  }
}

function personRow(box, id, name) {
  const row = box.querySelector("template[data-person-row]").content.firstElementChild.cloneNode(true);
  row.querySelector("input").value = id;
  row.querySelector("[data-person-name]").textContent = name;
  const role = row.querySelector("select");
  role.name = "trainer_roles." + id;
  role.setAttribute("aria-label", "Роль: " + name);
  return row;
}

function clearNewPerson(box) {
  box.querySelectorAll("[data-new-field]").forEach(field => { field.value = ""; });
  box.querySelector("[data-image-upload]").value = "";
  box.querySelector("[data-image-preview]").hidden = true;
}

async function addPerson(button) {
  const box = button.closest("[data-new-person]");
  const value = name => box.querySelector(`[data-new-field='${name}']`).value.trim();
  if (value("fio").length < 3) throw new Error("Укажите ФИО, не короче 3 символов.");
  const person = { fio: value("fio"), bio: value("bio") || null, photo: value("photo") || null, status: "published" };
  const saved = await request("/admin/trainers", "POST", person);
  const list = box.closest("fieldset").querySelector("[data-people]");
  list.querySelector("[data-people-empty]")?.remove();
  list.append(personRow(box, saved.id, person.fio));
  list.dispatchEvent(new Event("input", { bubbles: true }));
  clearNewPerson(box);
  box.open = false;
  notice("«" + person.fio + "» добавлен в список. Сохраните сбор, чтобы он появился на странице.");
}

function formBody(form) {
  const body = {};
  for (const input of form.elements) {
    if (!input.name || input.disabled || input.type === "submit") continue;
    let value = input.value;
    if (input.type === "radio") {
      if (input.checked) body[input.name] = value;
      continue;
    }
    if (input.type === "checkbox") {
      if (input.name === "interests") { body.interests ||= []; if (input.checked) body.interests.push(value); continue; }
      if (input.hasAttribute("data-list")) { body[input.name] ||= []; if (input.checked) body[input.name].push(value); continue; }
      value = input.checked;
    } else if (input.type === "number") {
      if (!value) { if (input.hasAttribute("data-nullable")) body[input.name] = null; continue; }
      value = Number(value);
      if (!Number.isFinite(value)) throw new Error("Введите число.");
      if (input.hasAttribute("data-kopecks")) value = Math.round(value * KOPECKS);
    } else if (input.hasAttribute("data-lines")) {
      value = lines(value);
    } else if (input.hasAttribute("data-kopecks-lines")) {
      value = lines(value).map(line => Math.round(Number(line.replace(/\s/g, "").replace(",", ".")) * KOPECKS));
      if (!value.every(Number.isFinite)) throw new Error("Суммы пишутся числами, каждая с новой строки.");
    } else if (input.hasAttribute("data-json")) {
      if (!value.trim()) continue;
      try { value = JSON.parse(value); } catch { throw new Error("Проверьте формат JSON в поле «" + input.closest("label").childNodes[0].textContent.trim() + "»."); }
    }
    if (input.name.includes(".")) {
      const [group, name] = input.name.split(".", 2);
      body[group] ||= {};
      body[group][name] = value;
    } else body[input.name] = value;
  }
  for (const editor of form.querySelectorAll("[data-modules]")) body[editor.dataset.modules] = [...editor.querySelectorAll(":scope > [data-module]")].map(moduleBody).filter(filled);
  if (body.repeat_password !== undefined) { if (body.password !== body.repeat_password) throw new Error("Пароли не совпадают. Введите новый пароль еще раз в оба поля."); delete body.repeat_password; }
  if (body.variant_sku === "") body.variant_sku = null;
  if (form.hasAttribute("data-registration")) body.ref = new URLSearchParams(location.search).get("ref") || null;
  return body;
}

function lines(text) {
  return text.split("\n").map(line => line.trim()).filter(Boolean);
}

function moduleValue(input, primary) {
  if (input.hasAttribute("data-module-check")) return input.checked;
  const text = input.value.trim();
  if (input.hasAttribute("data-module-lines")) return lines(text);
  if (input.hasAttribute("data-module-number")) return Number(text || 0);
  return primary ? text : text || null;
}

function moduleBody(row) {
  const values = [...row.querySelectorAll("[data-module-field]")].map((input, index) => [input.dataset.moduleField, moduleValue(input, index === 0)]);
  const [[, primary], ...rest] = values;
  if (!primary && rest.some(([, value]) => Array.isArray(value) ? value.length : value)) throw new Error(row.closest("[data-modules]").dataset.modulesRequired);
  return Object.fromEntries(values);
}

function filled(module) {
  return Object.values(module)[0];
}

function formError(form, message, field) {
  const box = form.querySelector("[data-error]");
  if (!box) { warn(message); return; }
  const control = invalidControl(form, field);
  box.textContent = control ? fieldMessage(control) : message;
  box.hidden = false;
  if (control) markInvalid(control, box);
}

async function refresh() {
  if (!navigator.onLine || document.documentElement.dataset.offlineCopy) return;
  const page = document.querySelector("#page");
  if (!page) return;
  const path = currentPath();
  const headers = {};
  if (token()) headers.authorization = `Bearer ${token()}`;
  if (path === "/cart") headers["x-cart-session"] = cartSession();
  const endpoint = "views" + (path === "/" ? "/" : path) + location.search;
  try {
    const response = await fetch(url(endpoint), { headers, cache: "no-store" });
    if (response.status === 401) {
      store(path.startsWith("/admin") ? officeKey : memberKey, null);
      return refresh();
    }
    if (!response.ok) throw new Error("Не удалось обновить страницу. Попробуйте позже.");
    const parsed = new DOMParser().parseFromString(await response.text(), "text/html");
    const next = parsed.querySelector("#page");
    if (!next) throw new Error("Не удалось обновить страницу. Попробуйте позже.");
    const contacts = path === "/cart" ? [...page.querySelectorAll("form[data-checkout] [name]")].map(input => ({ name: input.name, value: input.value, checked: input.checked })) : [];
    page.replaceWith(document.importNode(next, true));
    hideSkeleton();
    for (const saved of contacts) {
      const input = document.querySelector("form[data-checkout]")?.elements.namedItem(saved.name);
      if (input) { input.value = saved.value; if (input.type === "checkbox") input.checked = saved.checked; }
    }
    setupPage();
    void updateCartCount();
    return true;
  } catch (error) { warn(error.message); return false; }
}

async function refreshLiveView() {
  const live = document.documentElement.dataset.live;
  if (live === "cart" || (live && token(live === "office"))) await refresh();
}

async function updateCartCount() {
  if (!navigator.onLine || document.documentElement.dataset.offlineCopy) return;
  if (!stored("club_cart")) return;
  try {
    const cart = await request("/cart");
    document.querySelectorAll("[data-cart-count]").forEach(node => { node.textContent = cart.count || ""; });
  } catch {}
}

function checkoutReceipt(result) {
  const section = element("main", undefined, { id: "main", class: "site-article" });
  const heading = element("h1", "Заявка " + result.number + " принята", { tabindex: "-1" });
  section.append(heading, element("p", "Мы проверим состав и сумму заявки и свяжемся с вами."), element("p", "Предварительная сумма " + rubles(result.total_estimate)));
  if (!result.notified?.ok) section.append(notNotifiedNote());
  const payment = safeLink(result.payment_url, true);
  if (payment) section.append(element("a", "Оплатить через ЮKassa", { href: payment, class: "site-primary" }));
  section.append(token() ? element("a", "Мои заявки", { href: url("lk#orders") }) : element("a", "Вернуться в мерч", { href: url("merch") }));
  document.querySelector("#page").replaceChildren(section);
  heading.focus();
  window.scrollTo(0, 0);
}

function rubles(value) {
  return new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB", minimumFractionDigits: value % 100 ? 2 : 0 }).format(value / 100);
}

function estimateText(form, total) {
  return total ? "Предварительная сумма " + rubles(total) : form.querySelector("[data-quote]").dataset.pricePending;
}

function prepareOfficeFilters() {
  for (const form of document.querySelectorAll(".site-office form.site-filters")) {
    const selects = [...form.querySelectorAll("select")];
    if (!selects.length || form.querySelector("[data-action='office-filters']")) continue;
    const chosen = selects.filter(select => select.value).length;
    const toggle = element("button", chosen ? "Фильтры · " + chosen : "Фильтры", { type: "button", class: "office-filter-toggle", "data-action": "office-filters", "aria-expanded": "false" });
    form.prepend(toggle);
  }
}

function toggleOfficeFilters(button) {
  const open = button.closest("form").classList.toggle("is-open");
  button.setAttribute("aria-expanded", String(open));
}

let dockWatch;

function watchApplicationDock() {
  dockWatch?.disconnect();
  const dock = document.querySelector(".portfolio-dock");
  const application = document.querySelector("#application");
  if (!dock || !application || !("IntersectionObserver" in window)) return;
  dockWatch = new IntersectionObserver(([entry]) => dock.classList.toggle("is-hidden", entry.isIntersecting));
  dockWatch.observe(application);
}

function markApplicationSent() {
  document.querySelector(".portfolio-dock")?.remove();
  const button = document.querySelector(".portfolio-buy a[href='#application']");
  if (button) button.replaceWith(element("button", "Заявка отправлена", { class: "site-primary", type: "button", disabled: "" }));
}

function applicationReceipt(form, result) {
  const receipt = element("div", undefined, { role: "status", class: "portfolio-receipt", tabindex: "-1" });
  receipt.append(element("h3", "Заявка " + result.number + " принята"), element("p", "Участников " + result.participants + " · " + estimateText(form, result.total_estimate).toLowerCase()));
  if (result.starts_on) receipt.append(element("p", "Старт потока " + (form.querySelector("[name='cohort_id']:checked")?.dataset.start || result.starts_on)));
  if (result.message) receipt.append(element("p", result.message));
  receipt.append(element("p", "Мы свяжемся с вами, чтобы согласовать договор и оплату."));
  if (!result.notified?.ok) receipt.append(notNotifiedNote());
  form.replaceWith(receipt);
  markApplicationSent();
  receipt.focus();
}

function jsonOrNull(value) {
  try { return JSON.parse(value); } catch { return null; }
}

async function sha256hex(text) {
  const digest = await crypto.subtle.digest("SHA-256", utf8Encoder.encode(text));
  return [...new Uint8Array(digest)].map(byte => byte.toString(16).padStart(2, "0")).join("");
}

async function fingerprint(value) {
  return sha256hex(JSON.stringify(value));
}

async function solveCaptcha() {
  const task = await request("/portfolio/challenge");
  for (let number = 0; number <= task.maxnumber; number++) {
    if (await sha256hex(task.salt + number) === task.challenge) return { salt: task.salt, number, signature: task.signature };
  }
  throw new Error("Не удалось отправить заявку. Обновите страницу и попробуйте еще раз.");
}

function showQuote(form, text, failed = false) {
  const box = form.querySelector("[data-quote]");
  box.textContent = text;
  box.dataset.state = failed ? "error" : "ok";
}

async function quotePromo(button) {
  const form = button.form;
  const code = form.elements.promo_code.value.trim();
  if (!code) { showQuote(form, "Введите промокод.", true); return; }
  const applicant = form.querySelector("[data-applicant]:checked").value;
  const body = { applicant, promo_code: code, cohort_id: form.querySelector("[name='cohort_id']:checked")?.value };
  if (applicant === "organization") body.participants = Number(form.elements.participants.value) || undefined;
  button.disabled = true;
  try {
    const quote = await request(button.dataset.quoteApi, "POST", body);
    showQuote(form, [quote.message, estimateText(form, quote.total) + "."].filter(Boolean).join(" "));
  } catch (error) { showQuote(form, error.message, true); }
  finally { button.disabled = false; }
}

function toggleApplicant(input) {
  const group = input.form.querySelector("[data-organization]");
  const organization = input.value === "organization";
  group.hidden = !organization;
  group.querySelectorAll("input").forEach(field => { field.disabled = !organization; });
}

async function perform(target, body) {
  if (target.hasAttribute("data-member-action") && !token(false)) {
    location.href = url("lk?next=" + encodeURIComponent(currentPath() + location.hash));
    return;
  }
  if (target.dataset.confirm && !(await confirmAction(target.dataset.confirm, confirmLabel(target), target.classList.contains("site-danger")))) return;
  const path = target.dataset.api;
  const method = target.dataset.method || "POST";
  const cart = target.hasAttribute("data-cart");
  const checkout = target.hasAttribute("data-checkout");
  const application = target.hasAttribute("data-application");
  if (checkout && pendingCart) throw new Error("Дождитесь обновления корзины.");
  if (cart && pendingCheckout) throw new Error("Дождитесь отправки заявки.");
  const buttons = target.tagName === "FORM" ? [...target.querySelectorAll("button[type='submit'],button:not([type])")] : [target];
  if (buttons.some(unavailable)) return;
  const mark = focusMark();
  buttons.forEach(button => { button.setAttribute("aria-disabled", "true"); });
  const labelled = buttons.filter(button => !button.children.length && !button.hasAttribute("data-keep-label"));
  const oldText = labelled.map(button => button.textContent);
  labelled.forEach(button => { button.textContent = "Подождите…"; });
  const fields = checkout || application ? [...target.querySelectorAll("input,select,textarea")].map(input => ({ input, disabled: input.disabled })) : [];
  fields.forEach(({ input }) => { input.disabled = true; });
  let headers = {};
  try {
    if (cart) pendingCart++;
    if (checkout) {
      pendingCheckout = true;
      const key = "club_checkout:" + cartSession();
      const id = stored(key) || crypto.randomUUID();
      store(key, id);
      headers = { "idempotency-key": id };
      body = { ...body, captcha: await solveCaptcha() };
    }
    if (application) {
      const key = "club_application:" + path;
      const print = await fingerprint([body, token() ? "member" : "guest"]);
      const saved = jsonOrNull(stored(key));
      const id = saved?.print === print ? saved.id : crypto.randomUUID();
      store(key, JSON.stringify({ id, print }));
      headers = { "idempotency-key": id };
      body = { ...body, captcha: await solveCaptcha() };
    }
    if (target.hasAttribute("data-support-create")) {
      const saved = jsonOrNull(sessionGet("club-support-pending"));
      const pending = saved?.id && saved?.key ? saved : { id: crypto.randomUUID(), key: [...crypto.getRandomValues(new Uint8Array(32))].map(value => value.toString(16).padStart(2, "0")).join("") };
      sessionSet("club-support-pending", JSON.stringify(pending));
      body = { ...body, ...pending };
    }
    if (body && path.startsWith("/admin/support/") && !body.message?.trim()) delete body.message;
    const result = await request(path, method, body, headers);
    if (target.dataset.login && result.code_required) {
      showStaffCode(target, body.email, result.sent);
    } else if (target.dataset.login) {
      if (!result.token) throw new Error("Не удалось подтвердить вход. Попробуйте войти снова.");
      if (!store(target.dataset.login === "office" ? officeKey : memberKey, result.token)) throw new Error("Не удалось сохранить вход. Разрешите хранилище браузера.");
      const next = new URLSearchParams(location.search).get("next");
      if (next?.startsWith("/") && !next.startsWith("//") && !/[\\\x00-\x20]/.test(next)) location.href = url(next);
      else await refresh();
    } else if (application) {
      store("club_application:" + path, null);
      applicationReceipt(target, result);
    } else if (checkout) {
      store("club_checkout:" + cartSession(), null);
      checkoutReceipt(result);
      void updateCartCount();
    } else if (target.hasAttribute("data-registration") && result.confirm_required) {
      rememberEmail(body.email);
      location.href = url("confirm");
    } else if (target.hasAttribute("data-registration")) {
      target.replaceWith(element("div", "Заявка сохранена. Мы проверим статус выпускника, обычно это занимает 1-2 рабочих дня.", { role: "status", class: "site-panel" }));
    } else if (target.dataset.continue) {
      rememberEmail(body.email);
      location.href = url(target.dataset.continue + location.search);
    } else if (target.hasAttribute("data-delete-profile")) {
      store(memberKey, null);
      store("club_cart", null);
      clearSensitiveStorage();
      location.href = url("/");
    } else if (target.hasAttribute("data-support-create")) {
      sessionSet("club-support-access", JSON.stringify({ id: result.id, key: body.key }));
      sessionRemove("club-support-pending");
      const receipt = element("div", undefined, { role: "status", class: "site-panel" });
      const access = "Номер: " + result.id + "\nКод: " + body.key;
      const copy = element("button", "Скопировать номер и код", { type: "button", class: "lux-btn lux-btn--ghost lux-btn--sm", "data-action": "copy", "data-value": access });
      receipt.append(element("p", "Обращение отправлено. Скопируйте номер и код доступа: без них переписку не открыть, мы их не восстанавливаем."), element("p", "Номер: " + result.id), element("p", "Код: " + body.key), copy);
      target.replaceWith(receipt);
      await supportThread({ id: result.id, key: body.key });
    } else if (result.payment_url) {
      const payment = safeLink(result.payment_url, true);
      if (!payment) throw new Error("Не удалось получить ссылку на оплату. Обратитесь в поддержку.");
      const link = element("a", "Оплатить через ЮKassa", { href: payment, class: "site-primary" });
      target.after(link);
      notice("Заявка " + result.number + " сохранена.");
    } else if (target.dataset.openRecord && result.id) {
      rememberWarnings(result.warnings);
      location.href = url(target.dataset.openRecord + encodeURIComponent(result.id));
    } else if (target.dataset.next) {
      location.href = url(target.dataset.next);
    } else if (target.dataset.replaceWith) {
      const panel = document.getElementById(target.dataset.replaceWith).content.firstElementChild.cloneNode(true);
      target.replaceWith(panel);
      panel.querySelector("h2")?.setAttribute("tabindex", "-1");
      panel.querySelector("h2")?.focus();
    } else if (target.dataset.success) {
      notice(target.dataset.success);
      target.reset();
    } else if (path === "/podcasts/subscribe") {
      notice("Заявка на подписку " + result.number + " сохранена. Мы свяжемся с вами.");
    } else {
      if (cart) store("club_checkout:" + cartSession(), null);
      if (cart && currentPath() !== "/cart") {
        void updateCartCount();
        notice("Корзина обновлена.");
      } else {
        rememberWarnings(result.warnings);
        if (await refresh()) notice(cart ? "Корзина обновлена." : target.dataset.done || "Изменения сохранены.");
      }
    }
  } finally {
    if (checkout) pendingCheckout = false;
    fields.forEach(({ input, disabled }) => { input.disabled = disabled; });
    if (cart) pendingCart--;
    buttons.forEach(button => { button.removeAttribute("aria-disabled"); });
    labelled.forEach((button, index) => { button.textContent = oldText[index]; });
    restoreFocus(mark);
  }
}

function unavailable(button) {
  return button.disabled || button.getAttribute("aria-disabled") === "true";
}

function reading(strict = false) {
  try {
    const parsed = JSON.parse(stored(readingKey, '{"saved":[],"recent":[],"read":[]}'));
    const prefixes = { change: "changes", program: "dpo", portfolio: "portfolio", podcast: "podcasts", event: "events", news: "news", merch: "merch" };
    const clean = values => [...new Map((Array.isArray(values) ? values : []).filter(item => item && Object.hasOwn(prefixes, item.kind) && /^[\w-]{1,200}$/.test(item.id) && typeof item.title === "string" && item.title.trim() && item.title.length <= 1000 && item.path === "/" + prefixes[item.kind] + "/" + item.id && Number.isFinite(item.at) && item.at > 0).map(item => [item.path, item])).values()];
    return { saved: clean(parsed.saved).slice(0, 200), recent: clean(parsed.recent).slice(0, 12), read: Array.isArray(parsed.read) ? parsed.read.filter(value => /^\/changes\/[\w-]{1,200}$/.test(value)).slice(0, 500) : [] };
  } catch { if (strict) throw new Error("Сохраненные материалы повреждены. Очистите данные сайта в настройках браузера и обновите страницу."); return { saved: [], recent: [], read: [] }; }
}

function writeReading(data) {
  store(readingKey, JSON.stringify(data));
  renderReading();
}

function emptyState(title) {
  const box = element("div", undefined, { class: "site-empty", role: "status" });
  box.append(element("p", title, { class: "site-empty__title" }));
  return box;
}

const READING_KINDS = { portfolio: "Дополнительное образование", program: "Программа ДПО", news: "Новость", change: "Изменение в праве", podcast: "Подкаст", event: "Событие", merch: "Мерч" };
const savedDate = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "long", year: "numeric", timeZone: "Europe/Moscow" });

function readingRow(item, removable) {
  const row = element("div", undefined, { class: "site-reading-row" });
  const meta = [READING_KINDS[item.kind], item.at ? (removable ? "сохранено " : "открыто ") + savedDate.format(item.at).replace(" г.", "") : ""].filter(Boolean).join(" · ");
  const text = element("div", undefined, { class: "site-reading-row__text" });
  if (meta) text.append(element("span", meta, { class: "site-reading-row__meta" }));
  text.append(element("a", item.title, { href: url(item.path), class: "site-reading-item" }));
  row.append(text);
  if (removable) row.append(element("button", "Убрать", { class: "lux-link", "data-action": "remove-saved", "data-href": item.path, "aria-label": "Убрать «" + item.title + "»" }));
  return row;
}

function renderReading() {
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
    for (const item of items) list.append(readingRow(item, list.dataset.readingList === "saved"));
  });
  document.querySelectorAll("[data-reading-path]").forEach(article => { article.hidden = !!document.querySelector("[data-unread-filter]")?.checked && data.read.includes(article.dataset.readingPath); });
}

function alignOfficeNavigation() {
  const navigation = document.querySelector("#office-navigation");
  const active = navigation?.querySelector("[aria-current]");
  if (!active || !navigation.clientHeight) return;
  const container = navigation.getBoundingClientRect();
  const item = active.getBoundingClientRect();
  if (item.bottom > container.bottom) navigation.scrollTop += item.bottom - container.bottom + 8;
  if (item.top < container.top) navigation.scrollTop += item.top - container.top - 8;
}

const CABINET_SECTIONS = ["club-overview", "orders", "achievements", "community", "points"];
let cabinetSectionOpened = false;

function cabinetTabs() {
  return currentPath() === "/lk" ? document.querySelector(".cabinet-tabs") : null;
}

function revealTab(link) {
  const strip = link.parentElement;
  const left = link.offsetLeft - strip.offsetLeft;
  if (left < strip.scrollLeft || left + link.offsetWidth > strip.scrollLeft + strip.clientWidth) strip.scrollLeft = left - (strip.clientWidth - link.offsetWidth) / 2;
}

function showCabinetSection(section) {
  for (const link of cabinetTabs()?.querySelectorAll("a[href^='#']") || []) {
    if (link.hash.slice(1) !== section) { link.removeAttribute("aria-current"); continue; }
    link.setAttribute("aria-current", "true");
    revealTab(link);
  }
  for (const panel of document.querySelectorAll(".cabinet-panel")) panel.hidden = panel.id !== section;
}

function openCabinetSection() {
  const tabs = cabinetTabs();
  if (!tabs) return;
  document.querySelector(".cabinet-panels")?.classList.add("is-tabbed");
  const requested = location.hash.slice(1) || new URLSearchParams(location.search).get("section");
  const deepLink = CABINET_SECTIONS.includes(requested);
  showCabinetSection(deepLink ? requested : CABINET_SECTIONS[0]);
  if (cabinetSectionOpened || !deepLink) return;
  tabs.scrollIntoView({ block: "start", behavior: "instant" });
  cabinetSectionOpened = true;
}

function switchCabinetSection(event) {
  const link = event.target.closest?.("a[href^='#']");
  const tabs = cabinetTabs();
  const section = link?.hash.slice(1);
  if (!tabs || !CABINET_SECTIONS.includes(section)) return;
  event.preventDefault();
  history.replaceState(history.state, "", link.hash);
  showCabinetSection(section);
  if (link.closest(".cabinet-tabs")) return;
  tabs.scrollIntoView({ block: "start", behavior: "instant" });
  focusHeading(document.getElementById(section));
}

function setupPage() {
  prepareDiscovery(url);
  if (document.querySelector("#program-data")) void import("./catalog.js").then(mod => mod.prepareCatalog(url, notice));
  if (document.querySelector(".lux-home")) void import("./home.js").then(mod => mod.prepareHome());
  if (document.querySelector(".lux-themis")) void import("./themis.js").then(mod => mod.prepareThemis());
  if (document.querySelector("[data-give-form]")) void import("./give.js").then(mod => mod.prepareGive({ request, solveCaptcha, safeLink, formError }));
  if (document.querySelector("[data-modules]")) void loadCourse().then(mod => mod.prepareCourse());
  if (document.querySelector("[data-program-editor]")) void import("./program-editor.js").then(mod => mod.prepareProgramEditor());
  if (document.querySelector("textarea[data-rich]")) void loadFormat().then(mod => { cachedFormat = mod; });
  alignOfficeNavigation();
  openCabinetSection();
  const recent = document.querySelector("[data-reading-title]");
  if (recent) {
    try {
      const data = reading(true);
      const path = currentPath();
      data.recent = [{ kind: ({ dpo: "program", podcasts: "podcast", events: "event", changes: "change" })[recent.dataset.readingKind] || recent.dataset.readingKind, id: path.split("/").pop(), title: recent.dataset.readingTitle, path, at: Date.now() }, ...data.recent.filter(item => item.path !== path)].slice(0, 12);
      store(readingKey, JSON.stringify(data));
    } catch (error) { warn(error.message); }
  }
  renderReading();
  prefillEmail();
  void prefillContacts();
  watchApplicationDock();
  prepareOfficeFilters();
  showOfficeWarnings();
  document.querySelectorAll("[data-member-link]").forEach(link => {
    link.dataset.guestLabel ||= link.textContent;
    link.dataset.guestHref ||= link.getAttribute("href");
    link.href = token(false) ? url("lk") : link.dataset.guestHref;
    link.textContent = token(false) ? "Кабинет" : link.dataset.guestLabel;
  });
  document.querySelectorAll("[data-guest-only]").forEach(link => { link.hidden = Boolean(token(false)); });
  document.querySelectorAll("[data-member-only]").forEach(node => { node.hidden = !token(false); });
  document.querySelectorAll("[data-office-only]").forEach(node => { node.hidden = !token(true); });
  document.querySelectorAll("[data-reveal]").forEach(node => { node.setAttribute("data-revealed", "true"); node.classList.add("is-visible", "is-in"); });
  document.querySelectorAll("audio").forEach(audio => {
    const id = audio.closest("[data-episode]")?.dataset.episode;
    if (!id) return;
    const key = "pod-pos-" + id;
    let lastSavedAt = 0;
    const savePos = () => { lastSavedAt = Date.now(); store(key, String(Math.floor(audio.currentTime))); };
    audio.addEventListener("loadedmetadata", () => { const position = Number(stored(key, "0")); if (Number.isFinite(position) && position < audio.duration - 5) audio.currentTime = Math.max(0, position); });
    audio.addEventListener("timeupdate", () => { if (Date.now() - lastSavedAt >= 5000) savePos(); });
    audio.addEventListener("pause", savePos);
    audio.addEventListener("ended", savePos);
    let retried = false;
    let refreshing = false;
    const player = audio.closest(".site-player");
    const retry = player.querySelector("[data-audio-retry]");
    const failure = player.querySelector("[data-audio-error]");
    const renew = async () => {
      if (refreshing) return;
      refreshing = true;
      const position = audio.currentTime;
      const playing = !audio.paused;
      try {
        const fresh = await request("/podcasts");
        const source = safeLink(fresh.items.find(item => item.id === id)?.audio_url);
        if (!source) throw new Error("Ссылка на аудио недоступна. Проверьте подписку или повторите позже.");
        failure.hidden = true;
        retry.hidden = true;
        audio.addEventListener("loadedmetadata", () => {
          if (position > 0 && position < audio.duration - 5) audio.currentTime = position;
          if (playing) void audio.play().catch(() => {});
        }, { once: true });
        audio.src = source;
        audio.load();
      } catch (error) {
        failure.textContent = error.message;
        failure.hidden = false;
        retry.hidden = false;
      } finally { refreshing = false; }
    };
    retry.addEventListener("click", () => { retried = true; void renew(); });
    audio.addEventListener("error", () => {
      if (!retried) { retried = true; void renew(); }
      else { failure.textContent = "Не удалось загрузить аудио. Проверьте соединение и повторите."; failure.hidden = false; retry.hidden = false; }
    });
  });
  document.dispatchEvent(new Event("club-page-ready"));
}

async function supportThread(access) {
  if (!/^[a-f0-9]{64}$/.test(access.key) || !/^[0-9a-f-]{36}$/.test(access.id)) throw new Error("Проверьте номер обращения и код доступа.");
  const thread = await request("/support/" + access.id, "GET", undefined, { "x-support-key": access.key });
  const section = document.querySelector("#support-thread");
  section.replaceChildren(element("h3", "Переписка по обращению " + access.id));
  for (const message of thread.messages || []) section.append(element("p", (message.author === "visitor" ? "Вы: " : "Поддержка: ") + message.text));
  if (thread.status !== "closed") {
    const form = element("form", undefined, { "data-support-message": "true" });
    form.append(element("label", "Сообщение"));
    const textarea = element("textarea", undefined, { name: "message", required: "true", minlength: "5", maxlength: "4000", "aria-label": "Сообщение в поддержку" });
    form.append(textarea, element("button", "Отправить"));
    form.addEventListener("submit", async event => {
      event.preventDefault();
      const button = form.querySelector("button");
      button.disabled = true;
      try { await request("/support/" + access.id + "/messages", "POST", { message: textarea.value }, { "x-support-key": access.key }); await supportThread(access); }
      catch (error) { warn(error.message); } finally { button.disabled = false; }
    });
    section.append(form);
  }
  const remove = element("button", "Удалить обращение", { class: "site-danger" });
  remove.addEventListener("click", async () => {
    if (!(await confirmAction("Удалить переписку по этому обращению? Восстановить ее нельзя.", "Удалить", true))) return;
    try { await request("/support/" + access.id, "DELETE", undefined, { "x-support-key": access.key }); section.replaceChildren(element("p", "Обращение удалено.")); sessionRemove("club-support-access"); }
    catch (error) { warn(error.message); }
  });
  section.append(remove);
}

async function download(button) {
  const headers = token() ? { authorization: `Bearer ${token()}` } : {};
  const response = await fetch(url("api" + button.dataset.download), { headers });
  if (!response.ok) throw new Error("Не удалось скачать файл. Проверьте доступ и повторите.");
  const blobUrl = URL.createObjectURL(await response.blob());
  const served = /filename="([^"]+)"/.exec(response.headers.get("content-disposition") || "");
  const link = element("a", undefined, { href: blobUrl, download: button.dataset.filename || served?.[1] || "club-export" });
  link.click();
  setTimeout(() => URL.revokeObjectURL(blobUrl), 1000);
}

document.addEventListener("submit", async event => {
  const form = event.target;
  if (!(form instanceof HTMLFormElement) || (!form.dataset.api && !form.hasAttribute("data-support-open"))) return;
  event.preventDefault();
  const errorBox = form.querySelector("[data-error]");
  if (errorBox) errorBox.hidden = true;
  clearInvalid(form);
  try {
    if (form.hasAttribute("data-support-open")) { await supportThread(formBody(form)); return; }
    await perform(form, form.hasAttribute("data-file") ? new FormData(form) : formBody(form));
  } catch (error) { formError(form, error.message, error.field); }
});

document.addEventListener("input", event => {
  const box = event.target.closest?.("form")?.querySelector("[data-error]");
  if (box && !box.hidden) box.hidden = true;
});

let cachedFormat = null;
document.addEventListener("click", switchCabinetSection);
document.addEventListener("keydown", event => {
  if (event.key === "Tab" && cachedFormat) cachedFormat.formatKey(event);
});

document.addEventListener("click", event => {
  for (const menu of document.querySelectorAll(".office-more[open]")) if (!menu.contains(event.target)) menu.open = false;
});

document.addEventListener("keydown", event => {
  if (event.key !== "Escape") return;
  const menu = event.target.closest?.(".office-more[open]");
  if (!menu) return;
  menu.open = false;
  menu.querySelector("summary").focus();
});

document.addEventListener("click", async event => {
  const target = event.target.closest("[data-action],button[data-api],[data-download]");
  if (!target) return;
  try {
    if (target.dataset.download) { await download(target); return; }
    if (target.dataset.api) { await perform(target, target.dataset.method === "GET" || target.dataset.method === "DELETE" ? undefined : target.dataset.body ? JSON.parse(target.dataset.body) : {}); return; }
    const action = target.dataset.action;
    if (action === "refresh") await refresh();
    else if (action === "close-toast") target.closest("#toast-error").hidden = true;
    else if (action.startsWith("module-")) (await loadCourse()).moduleAction(target, action);
    else if (action === "format") (await loadFormat()).formatAction(target);
    else if (action === "add-person") await addPerson(target);
    else if (action === "quote") await quotePromo(target);
    else if (action === "office-menu") { if (toggleMenu(target)) alignOfficeNavigation(); }
    else if (action === "menu") toggleMenu(target);
    else if (action === "office-filters") toggleOfficeFilters(target);
    else if (action === "logout" || action === "logout-office") {
      let failure;
      try { if (action === "logout-office" && token(true)) await request("/auth/admin-logout", "POST", {}); }
      catch (error) { failure = error; }
      finally {
        store(action === "logout-office" ? officeKey : memberKey, null);
        clearSensitiveStorage();
      }
      if (action === "logout") store("club_cart", null);
      await refresh();
      if (failure) throw failure;
    } else if (action === "cookies") openCookies(target);
    else if (action.startsWith("cookies-")) chooseCookies(action === "cookies-all" ? "all" : "essential");
    else if (action.startsWith("vision")) vision(action);
    else if (action === "save") {
      const data = reading(true);
      const path = target.dataset.href;
      if (data.saved.some(item => item.path === path)) data.saved = data.saved.filter(item => item.path !== path);
      else {
        if (data.saved.length >= 200) throw new Error("Уже сохранено 200 материалов. Удалите один, чтобы добавить новый.");
        const kind = { dpo: "program", podcasts: "podcast", events: "event", changes: "change" }[target.dataset.kind] || target.dataset.kind;
        data.saved.unshift({ path, title: target.dataset.title, kind, id: path.split("/").pop(), at: Date.now() });
      }
      writeReading(data);
    } else if (action === "remove-saved") {
      const data = reading(true);
      const removed = data.saved.find(item => item.path === target.dataset.href);
      if (!removed) { renderReading(); return; }
      data.saved = data.saved.filter(item => item.path !== target.dataset.href);
      if (!store(readingKey, JSON.stringify(data))) return;
      removedReading = removed;
      renderReading();
      const box = document.querySelector("[data-reading-undo]");
      if (box) { box.hidden = false; box.querySelector("span").textContent = "Удалено: «" + removed.title + "»."; box.querySelector("button").focus(); }
    } else if (action === "undo-reading") {
      const data = reading(true);
      if (!removedReading) return;
      if (data.saved.length >= 200 && !data.saved.some(item => item.path === removedReading.path)) throw new Error("Уже сохранено 200 материалов. Освободите место, чтобы отменить удаление.");
      if (!data.saved.some(item => item.path === removedReading.path)) data.saved.unshift(removedReading);
      if (!store(readingKey, JSON.stringify(data))) return;
      removedReading = null;
      renderReading();
      document.querySelector("[data-reading-search]")?.focus();
      document.querySelector("[data-reading-undo]").hidden = true;
    }
    else if (action === "mark-read") {
      const data = reading(true);
      const path = target.dataset.href;
      data.read = data.read.includes(path) ? data.read.filter(value => value !== path) : [path, ...data.read].slice(0, 500);
      writeReading(data);
    } else if (action === "clear-reading") {
      const data = reading(true); data.recent = []; writeReading(data);
    } else if (action === "copy" || action === "copy-invite") {
      await copyText(action === "copy" ? target.dataset.value : location.origin + url("join?ref=" + encodeURIComponent(target.dataset.code)), target);
    } else if (action === "media-preview") {
      const response = await fetch(url("api/admin/media/" + encodeURIComponent(target.dataset.fileId || "") + "/content"), { headers: { authorization: `Bearer ${token(true)}` } });
      if (!response.ok) throw new Error("Не удалось открыть файл. Проверьте доступ и повторите.");
      const blob = URL.createObjectURL(await response.blob());
      const content = document.querySelector("#dialog-content");
      content.replaceChildren(element("h2", target.dataset.title, { id: "dialog-title" }));
      const type = target.dataset.fileType.startsWith("image/") ? "img" : "audio";
      content.append(element(type, undefined, { src: blob, ...(type === "img" ? { alt: target.dataset.title } : { controls: "" }) }));
      const dialog = document.querySelector("#site-dialog");
      dialog.addEventListener("close", () => { URL.revokeObjectURL(blob); content.replaceChildren(); }, { once: true });
      dialog.showModal();
    } else if (action === "close-dialog") document.querySelector("#site-dialog").close();
    else if (action.startsWith("audio-")) {
      const audio = target.closest(".site-player").querySelector("audio");
      audio.currentTime = Math.max(0, Math.min(audio.duration || 0, audio.currentTime + (action === "audio-back" ? -15 : 15)));
    } else if (action === "video") {
      const href = safeLink(target.dataset.video);
      const parsed = href ? new URL(href) : null;
      if (!parsed || parsed.protocol !== "https:" || (parsed.hostname !== "rutube.ru" && parsed.hostname !== "www.rutube.ru")) throw new Error("Видео недоступно. Попробуйте обновить страницу позже.");
      target.replaceWith(element("iframe", undefined, { src: parsed.href, title: "Видео подкаста", allow: "fullscreen", allowfullscreen: "", loading: "lazy", class: "site-video" }));
    } else if (action === "leave-mini") {
      sessionRemove("club_telegram_preview"); sessionRemove("club_pwa"); location.href = url("");
    } else if (action === "telegram-login") {
      const initData = window.Telegram?.WebApp?.initData;
      if (!initData) throw new Error("Откройте мини-приложение клуба в Telegram или войдите по почте.");
      const response = await request("/auth/telegram", "POST", { initData });
      if (!response.token || !store(memberKey, response.token)) throw new Error("Не удалось сохранить вход. Разрешите хранилище браузера.");
      location.href = url("lk");
    } else if (action === "push-subscribe") await subscribePush();
  } catch (error) { warn(error.message); }
});

function vision(action) {
  const html = document.documentElement;
  if (action === "vision") {
    const on = html.classList.toggle("vis");
    document.querySelector("#vision").hidden = !on;
    closeMenus();
    focusVision(on);
  }
  else if (action === "vision-size") { const current = Number(html.style.getPropertyValue("--vis-zoom") || "1"); html.style.setProperty("--vis-zoom", String(current >= 1.4 ? 1 : Math.round((current + 0.2) * 10) / 10)); }
  else if (action === "vision-scheme") { const schemes = ["bw", "wb", "bb"]; html.dataset.visScheme = schemes[(schemes.indexOf(html.dataset.visScheme || "bw") + 1) % 3]; }
  else if (action === "vision-images") html.classList.toggle("vis-noimg");
  else if (action === "vision-serif") html.classList.toggle("vis-serif");
  else if (action === "vision-spacing") html.classList.toggle("vis-spacing");
  store("club_vision", JSON.stringify({ on: html.classList.contains("vis"), zoom: html.style.getPropertyValue("--vis-zoom") || "1", scheme: html.dataset.visScheme || "bw", images: !html.classList.contains("vis-noimg"), serif: html.classList.contains("vis-serif"), spacing: html.classList.contains("vis-spacing") }));
  renderVision(html);
  document.dispatchEvent(new Event("club-vision-change"));
}

let cookieOpener = null;
const COOKIE_CHOICES = { all: "все cookies", "1": "все cookies", essential: "только необходимые", "0": "только необходимые" };

function openCookies(trigger) {
  const banner = document.querySelector("#cookie-banner");
  if (!banner) return;
  cookieOpener = trigger;
  const choice = banner.querySelector("[data-cookie-choice]");
  const saved = COOKIE_CHOICES[stored("club_cookie_consent")];
  choice.hidden = !saved;
  choice.textContent = saved ? "Сейчас выбрано: " + saved + "." : "";
  banner.hidden = false;
  banner.querySelector("button").focus();
}

function chooseCookies(choice) {
  store("club_cookie_consent", choice);
  document.querySelector("#cookie-banner").hidden = true;
  if (cookieOpener?.isConnected) cookieOpener.focus();
  else focusPageStart();
  cookieOpener = null;
  if (choice === "all") void pageview();
}

async function pageview() {
  if (!["all", "1"].includes(stored("club_cookie_consent")) || currentPath().startsWith("/admin")) return;
  try { await fetch(url("api/analytics/pageview"), { method: "POST", credentials: "omit", headers: { "content-type": "application/json" }, body: JSON.stringify({ path: currentPath() }) }); } catch {}
}

async function subscribePush() {
  if (!token(false)) throw new Error("Сначала войдите в кабинет.");
  if (!navigator.serviceWorker || !window.PushManager || !window.isSecureContext) throw new Error("Уведомления недоступны в этом браузере.");
  const config = await request("/push/vapid");
  if (!config.key) throw new Error("Уведомления пока не подключены.");
  const registration = await navigator.serviceWorker.ready;
  const padded = config.key.replace(/-/g, "+").replace(/_/g, "/");
  const key = Uint8Array.from(atob(padded), character => character.charCodeAt(0));
  const subscription = await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
  await request("/me/push/subscribe", "POST", subscription.toJSON()); notice("Уведомления включены.");
}

document.addEventListener("input", event => {
  if (event.target.matches("[data-reading-search]")) renderReading();
  if (event.target.matches("[data-quote-input]")) showQuote(event.target.form, "");
});
document.addEventListener("focusin", event => {
  if (event.target.matches?.(":focus-visible")) event.target.closest(".dpo-starts-grid article, .cabinet-tabs a")?.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "instant" });
});
function choosePointsReason(select) {
  const form = select.form;
  form.querySelectorAll("[data-points-field]").forEach(field => {
    const shown = field.dataset.pointsField === select.value;
    field.hidden = !shown;
    field.querySelectorAll("input,select").forEach(input => { input.disabled = !shown; });
  });
  const programs = form.elements.program_id;
  const source = document.getElementById("point-programs");
  if (select.value === "program" && source && programs.options.length === 1) programs.append(source.content.cloneNode(true));
}

document.addEventListener("change", event => {
  if (event.target.matches("[data-person] input[type='checkbox']")) event.target.closest("[data-person]").querySelector("select").disabled = !event.target.checked;
  if (event.target.matches("[data-image-upload]")) void uploadPhoto(event.target);
  if (event.target.matches("[data-auto-submit]") && (event.target.type !== "file" || event.target.files.length)) event.target.form.requestSubmit();
  if (event.target.matches("[data-points-reason]")) choosePointsReason(event.target);
  if (event.target.matches("[data-audio-rate]")) event.target.closest(".site-player").querySelector("audio").playbackRate = Number(event.target.value);
  if (event.target.matches("[data-unread-filter],[data-reading-kind]")) renderReading();
  if (event.target.matches("[data-applicant]")) { toggleApplicant(event.target); showQuote(event.target.form, ""); }
  if (event.target.matches("input[name='interests']")) {
    const selected = event.target.form.querySelectorAll("input[name='interests']:checked");
    const fieldset = event.target.closest("fieldset");
    const limit = fieldset.querySelector("[data-interest-limit]");
    const full = selected.length > Number(fieldset.dataset.maxInterests);
    if (full) event.target.checked = false;
    if (limit) limit.textContent = full ? "Можно выбрать не больше " + fieldset.dataset.maxInterests + " интересов." : "";
  }
});
document.addEventListener("keydown", event => {
  if (event.key !== "Escape") return;
  closeMenus();
  dismissLoginHint(event.target);
});
for (const join of document.querySelectorAll(".club-header__join")) {
  join.addEventListener("focusout", restoreLoginHint);
  join.addEventListener("mouseleave", restoreLoginHint);
}
document.addEventListener("club-reading-refresh", renderReading);
window.addEventListener("storage", event => {
  if (event.key === readingKey) renderReading();
  else if (event.key === memberKey || event.key === officeKey) void refresh();
});
window.addEventListener("beforeinstallprompt", event => event.preventDefault());

try {
  const settings = JSON.parse(stored("club_vision", "{}"));
  const html = document.documentElement;
  html.classList.toggle("vis", !!settings.on); html.dataset.visScheme = settings.scheme || "bw";
  html.style.setProperty("--vis-zoom", String([1, 1.2, 1.4].includes(Number(settings.zoom)) ? settings.zoom : 1));
  for (const [key, css] of [["images", "vis-noimg"], ["serif", "vis-serif"], ["spacing", "vis-spacing"]]) html.classList.toggle(css, key === "images" ? settings.images === false : !!settings[key]);
  document.querySelector("#vision").hidden = !settings.on;
} catch {}
renderVision();
const cookieBanner = document.querySelector("#cookie-banner");
if (cookieBanner) cookieBanner.hidden = ["all", "essential", "0", "1"].includes(stored("club_cookie_consent"));
if (needsMini(currentPath())) void import("./mini.js").then(mod => mod.prepareMini(currentPath(), url));
const chromeSizes = [[".mobile-tabs", "--tabs-h", 0], ["#cookie-banner", "--cookie-h", 32]];
const measureChrome = () => {
  const measurements = chromeSizes.map(([selector, property, gap]) => {
    const node = document.querySelector(selector);
    const pinned = node?.getClientRects().length && getComputedStyle(node).position === "fixed";
    return [property, (pinned ? node.getBoundingClientRect().height + gap : 0) + "px"];
  });
  for (const [property, value] of measurements) document.documentElement.style.setProperty(property, value);
};
const chromeObserver = new ResizeObserver(measureChrome);
for (const [selector] of chromeSizes) { const node = document.querySelector(selector); if (node) chromeObserver.observe(node); }
window.addEventListener("resize", measureChrome);
measureChrome();
function offlineNotice() {
  const box = document.querySelector("#offline-notice");
  if (!box) return;
  const timestamp = Number(document.documentElement.dataset.offlineCopy);
  box.hidden = navigator.onLine && !timestamp;
  const message = box.querySelector("[data-offline-message]");
  message.textContent = timestamp
    ? "Сохраненная копия от " + new Date(timestamp).toLocaleString("ru-RU") + ". Для актуальных данных подключитесь к интернету и обновите страницу."
    : "Нет подключения к интернету. Открытые раньше страницы можно читать, вход и отправка заявок недоступны.";
  box.querySelector("button").hidden = !navigator.onLine;
}

function saveReadingPage() {
  if (readingPageSaved || !navigator.onLine || document.documentElement.dataset.offlineCopy || document.body.dataset.offlineReading !== "true" || !navigator.serviceWorker.controller) return;
  readingPageSaved = true;
  void fetch(location.href, { credentials: "omit", headers: { "x-club-save-page": "1" } }).catch(() => { readingPageSaved = false; });
}

document.querySelector("[data-action='reload-online']")?.addEventListener("click", () => location.reload());
window.addEventListener("offline", offlineNotice);
window.addEventListener("online", () => { offlineNotice(); saveReadingPage(); });
offlineNotice();
if (navigator.serviceWorker && window.isSecureContext) {
  navigator.serviceWorker.addEventListener("controllerchange", saveReadingPage);
  const registerWorker = () => {
    void navigator.serviceWorker.register(url("sw.js"), { scope: base }).then(() => navigator.serviceWorker.ready).then(saveReadingPage).catch(() => {});
  };
  if (document.readyState === "complete") registerWorker();
  else window.addEventListener("load", registerWorker, { once: true });
}
setupPage();
prepareSkeleton(base);
void refreshLiveView().finally(hideSkeleton);
void updateCartCount();
void pageview();

