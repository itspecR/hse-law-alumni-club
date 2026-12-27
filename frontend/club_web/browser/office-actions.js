import { element, notice, warn } from "./dom.js";

const PHOTO_TYPES = ["image/jpeg", "image/png", "image/webp"];
const PHOTO_MAX_BYTES = 5 * 1024 * 1024;
const officeWarningsKey = "club-office-warnings";

export function rememberWarnings(warnings) {
  try {
    if (Array.isArray(warnings) && warnings.length) sessionStorage.setItem(officeWarningsKey, JSON.stringify(warnings));
    else sessionStorage.removeItem(officeWarningsKey);
  } catch {}
}

export function showOfficeWarnings() {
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

export async function uploadPhoto(input, request) {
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

export async function addPerson(button, request) {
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

export function prepareOfficeFilters() {
  for (const form of document.querySelectorAll(".site-office form.site-filters")) {
    const selects = [...form.querySelectorAll("select")];
    if (!selects.length || form.querySelector("[data-action='office-filters']")) continue;
    const chosen = selects.filter(select => select.value).length;
    const toggle = element("button", chosen ? "Фильтры · " + chosen : "Фильтры", { type: "button", class: "office-filter-toggle", "data-action": "office-filters", "aria-expanded": "false" });
    form.prepend(toggle);
  }
}

export function toggleOfficeFilters(button) {
  const open = button.closest("form").classList.toggle("is-open");
  button.setAttribute("aria-expanded", String(open));
}

export function alignOfficeNavigation() {
  const navigation = document.querySelector("#office-navigation");
  const active = navigation?.querySelector("[aria-current]");
  if (!active || !navigation.clientHeight) return;
  const container = navigation.getBoundingClientRect();
  const item = active.getBoundingClientRect();
  if (item.bottom > container.bottom) navigation.scrollTop += item.bottom - container.bottom + 8;
  if (item.top < container.top) navigation.scrollTop += item.top - container.top - 8;
}

export function choosePointsReason(select) {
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

export async function openMediaPreview(target, url, authToken) {
  const response = await fetch(url("api/admin/media/" + encodeURIComponent(target.dataset.fileId || "") + "/content"), { headers: { authorization: `Bearer ${authToken}` } });
  if (!response.ok) throw new Error("Не удалось открыть файл. Проверьте доступ и повторите.");
  const blob = URL.createObjectURL(await response.blob());
  const content = document.querySelector("#dialog-content");
  content.replaceChildren(element("h2", target.dataset.title, { id: "dialog-title" }));
  const type = target.dataset.fileType.startsWith("image/") ? "img" : "audio";
  content.append(element(type, undefined, { src: blob, ...(type === "img" ? { alt: target.dataset.title } : { controls: "" }) }));
  const dialog = document.querySelector("#site-dialog");
  dialog.addEventListener("close", () => { URL.revokeObjectURL(blob); content.replaceChildren(); }, { once: true });
  dialog.showModal();
}
