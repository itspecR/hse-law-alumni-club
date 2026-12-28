import { element, notice } from "./dom.js";

const CONFIRM_FALLBACK = "Подтвердить";

export async function copyText(text, trigger) {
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

export function confirmLabel(target) {
  if (target.dataset.confirmLabel) return target.dataset.confirmLabel;
  const button = target.tagName === "FORM" ? target.querySelector("button[type='submit'],button:not([type])") : target;
  return button?.textContent.trim() || CONFIRM_FALLBACK;
}

export function confirmAction(question, label, danger) {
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
