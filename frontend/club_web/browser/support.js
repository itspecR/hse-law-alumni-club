import { confirmAction } from "./dialogs.js";
import { element, sessionRemove, warn } from "./dom.js";

export async function supportThread(access, request) {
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
      try { await request("/support/" + access.id + "/messages", "POST", { message: textarea.value }, { "x-support-key": access.key }); await supportThread(access, request); }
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
