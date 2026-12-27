import { safeLink, store, stored } from "./dom.js";

export function prepareAudio(request) {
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
}

export function seekAudio(target, action) {
  const audio = target.closest(".site-player").querySelector("audio");
  audio.currentTime = Math.max(0, Math.min(audio.duration || 0, audio.currentTime + (action === "audio-back" ? -15 : 15)));
}

export function setAudioRate(select) {
  select.closest(".site-player").querySelector("audio").playbackRate = Number(select.value);
}
