import { openCabinetSection, switchCabinetSection } from "./cabinet.js";
import { confirmAction, confirmLabel, copyText } from "./dialogs.js";
import { prepareDiscovery } from "./discovery.js";
import {
  KOPECKS,
  element,
  jsonOrNull,
  lines,
  notice,
  rubles,
  safeLink,
  sessionGet,
  sessionRemove,
  sessionSet,
  store,
  stored,
  warn,
} from "./dom.js";
import { clearInvalid, fieldMessage, invalidControl, markInvalid } from "./field-errors.js";
import { focusMark, focusPageStart, restoreFocus } from "./focus.js";
import { closeMenus, dismissLoginHint, restoreLoginHint, toggleMenu } from "./menus.js";
import { prepareMini } from "./mini.js";
import { handleReadingAction, readingKey, recordRecentReading, renderReading } from "./reading.js";
import { hideSkeleton, prepareSkeleton } from "./skeleton.js";
import { focusVision, renderVision } from "./vision.js";

const utf8Encoder = new TextEncoder();
let courseModule = null;
let formatModule = null;
let audioModule = null;
let supportModule = null;
let officeModule = null;
let cachedFormat = null;

function loadCourse() {
  return (courseModule ||= import("./course.js"));
}

function loadFormat() {
  return (formatModule ||= import("./format.js"));
}

function loadAudio() {
  return (audioModule ||= import("./audio.js"));
}

function loadSupport() {
  return (supportModule ||= import("./support.js"));
}

function loadOffice() {
  return (officeModule ||= import("./office-actions.js"));
}
const base = document.body.dataset.base || "/";
const memberKey = "club_token";
const officeKey = "club_admin_token";
const authEmailKey = "club-auth-email";
const notNotifiedText = "Заявка сохранена, но сотрудники клуба могли не получить оповещение. Если мы не свяжемся с вами, напишите в поддержку и укажите номер заявки.";
const CONTACT_FIELDS = { contact_fio: me => me.alumni?.fio, contact_email: me => me.alumni?.contacts?.email, contact_phone: me => me.alumni?.contacts?.phone };
const COOKIE_CHOICES = { all: "все cookies", "1": "все cookies", essential: "только необходимые", "0": "только необходимые" };

let pendingCart = 0;
let pendingCheckout = false;
let readingPageSaved = false;
let dockWatch = null;
let cookieOpener = null;

function notNotifiedNote() {
  return element("p", notNotifiedText, { class: "lux-warning" });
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

function rememberEmail(value) {
  sessionSet(authEmailKey, value);
}

function prefillEmail() {
  const saved = sessionGet(authEmailKey) || "";
  document.querySelectorAll("input[data-auth-email]").forEach(input => { if (!input.value) input.value = saved; });
}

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

async function request(path, method = "GET", body, extra = {}) {
  if (!navigator.onLine && method !== "GET") throw new Error("Нет подключения к интернету. Подключитесь и повторите.");
  const headers = { accept: "application/json", ...extra };
  const session = token();
  if (session && !headers.authorization) headers.authorization = `Bearer ${session}`;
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

function estimateText(form, total) {
  return total ? "Предварительная сумма " + rubles(total) : form.querySelector("[data-quote]").dataset.pricePending;
}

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

function unavailable(button) {
  return button.disabled || button.getAttribute("aria-disabled") === "true";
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
      await (await loadSupport()).supportThread({ id: result.id, key: body.key }, request);
    } else if (result.payment_url) {
      const payment = safeLink(result.payment_url, true);
      if (!payment) throw new Error("Не удалось получить ссылку на оплату. Обратитесь в поддержку.");
      const link = element("a", "Оплатить через ЮKassa", { href: payment, class: "site-primary" });
      target.after(link);
      notice("Заявка " + result.number + " сохранена.");
    } else if (target.dataset.openRecord && result.id) {
      if (result.warnings?.length) (await loadOffice()).rememberWarnings(result.warnings);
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
        if (result.warnings?.length) (await loadOffice()).rememberWarnings(result.warnings);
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

function setupPage() {
  const path = currentPath();
  prepareDiscovery(url);
  if (document.querySelector("#program-data")) void import("./catalog.js").then(mod => mod.prepareCatalog(url, notice));
  if (document.querySelector(".lux-home")) void import("./home.js").then(mod => mod.prepareHome());
  if (document.querySelector(".lux-themis")) void import("./themis.js").then(mod => mod.prepareThemis());
  if (document.querySelector("[data-give-form]")) void import("./give.js").then(mod => mod.prepareGive({ request, solveCaptcha, safeLink, formError }));
  if (document.querySelector("[data-modules]")) void loadCourse().then(mod => mod.prepareCourse());
  if (document.querySelector("[data-program-editor]")) void import("./program-editor.js").then(mod => mod.prepareProgramEditor());
  if (document.querySelector("textarea[data-rich]")) void loadFormat().then(mod => { cachedFormat = mod; });
  if (document.querySelector("audio")) void loadAudio().then(mod => mod.prepareAudio(request));
  if (path.startsWith("/admin")) void loadOffice().then(mod => { mod.alignOfficeNavigation(); mod.prepareOfficeFilters(); mod.showOfficeWarnings(); });
  openCabinetSection(path);
  recordRecentReading(path);
  renderReading(url);
  prefillEmail();
  void prefillContacts();
  watchApplicationDock();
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
  document.dispatchEvent(new Event("club-page-ready"));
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

async function handleAction(target) {
  const action = target.dataset.action;
  if (handleReadingAction(action, target, url)) return;
  if (action === "refresh") await refresh();
  else if (action === "close-toast") target.closest("#toast-error").hidden = true;
  else if (action.startsWith("module-")) (await loadCourse()).moduleAction(target, action);
  else if (action === "format") (await loadFormat()).formatAction(target);
  else if (action === "add-person") await (await loadOffice()).addPerson(target, request);
  else if (action === "quote") await quotePromo(target);
  else if (action === "office-menu") { if (toggleMenu(target)) (await loadOffice()).alignOfficeNavigation(); }
  else if (action === "menu") toggleMenu(target);
  else if (action === "office-filters") (await loadOffice()).toggleOfficeFilters(target);
  else if (action === "logout" || action === "logout-office") {
    let failure;
    const isOffice = action === "logout-office";
    const activeToken = token(isOffice);
    try {
      if (activeToken) {
        await request(isOffice ? "/auth/admin-logout" : "/auth/logout", "POST", {}, { authorization: `Bearer ${activeToken}` });
      }
    }
    catch (error) { failure = error; }
    finally {
      store(isOffice ? officeKey : memberKey, null);
      clearSensitiveStorage();
    }
    if (!isOffice) store("club_cart", null);
    await refresh();
    if (failure) throw failure;
  } else if (action === "cookies") openCookies(target);
  else if (action.startsWith("cookies-")) chooseCookies(action === "cookies-all" ? "all" : "essential");
  else if (action.startsWith("vision")) vision(action);
  else if (action === "copy" || action === "copy-invite") {
    await copyText(action === "copy" ? target.dataset.value : location.origin + url("join?ref=" + encodeURIComponent(target.dataset.code)), target);
  } else if (action === "media-preview") {
    await (await loadOffice()).openMediaPreview(target, url, token(true));
  } else if (action === "close-dialog") document.querySelector("#site-dialog").close();
  else if (action.startsWith("audio-")) (await loadAudio()).seekAudio(target, action);
  else if (action === "video") {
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
}

document.addEventListener("submit", async event => {
  const form = event.target;
  if (!(form instanceof HTMLFormElement) || (!form.dataset.api && !form.hasAttribute("data-support-open"))) return;
  event.preventDefault();
  const errorBox = form.querySelector("[data-error]");
  if (errorBox) errorBox.hidden = true;
  clearInvalid(form);
  try {
    if (form.hasAttribute("data-support-open")) { await (await loadSupport()).supportThread(formBody(form), request); return; }
    await perform(form, form.hasAttribute("data-file") ? new FormData(form) : formBody(form));
  } catch (error) { formError(form, error.message, error.field); }
});

document.addEventListener("input", event => {
  const box = event.target.closest?.("form")?.querySelector("[data-error]");
  if (box && !box.hidden) box.hidden = true;
  if (event.target.matches("[data-reading-search]")) renderReading(url);
  if (event.target.matches("[data-quote-input]")) showQuote(event.target.form, "");
});

document.addEventListener("click", event => switchCabinetSection(event, currentPath()));
document.addEventListener("keydown", event => {
  if (event.key === "Tab" && cachedFormat) cachedFormat.formatKey(event);
});

document.addEventListener("click", event => {
  for (const menu of document.querySelectorAll(".office-more[open]")) if (!menu.contains(event.target)) menu.open = false;
});

document.addEventListener("keydown", event => {
  if (event.key !== "Escape") return;
  const menu = event.target.closest?.(".office-more[open]");
  if (menu) {
    menu.open = false;
    menu.querySelector("summary").focus();
    return;
  }
  closeMenus();
  dismissLoginHint(event.target);
});

document.addEventListener("click", async event => {
  const target = event.target.closest("[data-action],button[data-api],[data-download]");
  if (!target) return;
  try {
    if (target.dataset.download) { await download(target); return; }
    if (target.dataset.api) { await perform(target, target.dataset.method === "GET" || target.dataset.method === "DELETE" ? undefined : target.dataset.body ? JSON.parse(target.dataset.body) : {}); return; }
    await handleAction(target);
  } catch (error) { warn(error.message); }
});

document.addEventListener("focusin", event => {
  if (event.target.matches?.(":focus-visible")) event.target.closest(".dpo-starts-grid article, .cabinet-tabs a")?.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "instant" });
});

document.addEventListener("change", event => {
  if (event.target.matches("[data-person] input[type='checkbox']")) event.target.closest("[data-person]").querySelector("select").disabled = !event.target.checked;
  if (event.target.matches("[data-image-upload]")) void loadOffice().then(mod => mod.uploadPhoto(event.target, request));
  if (event.target.matches("[data-auto-submit]") && (event.target.type !== "file" || event.target.files.length)) event.target.form.requestSubmit();
  if (event.target.matches("[data-points-reason]")) void loadOffice().then(mod => mod.choosePointsReason(event.target));
  if (event.target.matches("[data-audio-rate]")) void loadAudio().then(mod => mod.setAudioRate(event.target));
  if (event.target.matches("[data-unread-filter],[data-reading-kind]")) renderReading(url);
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

for (const join of document.querySelectorAll(".club-header__join")) {
  join.addEventListener("focusout", restoreLoginHint);
  join.addEventListener("mouseleave", restoreLoginHint);
}
document.addEventListener("club-reading-refresh", () => renderReading(url));
window.addEventListener("storage", event => {
  if (event.key === readingKey) renderReading(url);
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
prepareMini(currentPath(), url);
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
