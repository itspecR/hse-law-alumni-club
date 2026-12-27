const REVEAL_MARGIN = "0px 0px -8% 0px";
const FOCUS_GAP = 8;
const PROGRESS_READERS = ".lux-hero__figure, .lux-hero__word, .lux-hero__foot, .lux-hero__next";
const reduce = matchMedia("(prefers-reduced-motion: reduce)");
let hero = null;
let heroStage = null;
let heroTravel = 0;
let readers = [];
let painted = "";
let farFrom = 1;
let queued = false;
let revealer = null;

function measureHero() {
  heroTravel = hero && heroStage ? hero.offsetHeight - heroStage.offsetHeight : 0;
}

function heroProgress() {
  if (heroTravel <= 0) return 0;
  return Math.min(1, Math.max(0, -hero.getBoundingClientRect().top / heroTravel));
}

function paintHero() {
  queued = false;
  if (!hero?.isConnected) return;
  const progress = reduce.matches ? 0 : heroProgress();
  const value = progress.toFixed(4);
  if (value === painted) return;
  painted = value;
  readers.forEach(node => node.style.setProperty("--p", value));
  hero.classList.toggle("is-far", progress > farFrom);
}

function requestHero() {
  if (queued || !hero) return;
  queued = true;
  requestAnimationFrame(paintHero);
}

addEventListener("scroll", requestHero, { passive: true });
addEventListener("resize", () => { measureHero(); requestHero(); });
reduce.addEventListener("change", requestHero);
document.addEventListener("focusin", event => event.target.closest(".lux-reveal")?.classList.add("is-in"));

function prepareReveal(root) {
  revealer?.disconnect();
  const nodes = [...root.querySelectorAll(".lux-reveal")];
  if (!("IntersectionObserver" in window)) { nodes.forEach(node => node.classList.add("is-in")); return; }
  revealer = new IntersectionObserver(entries => entries.forEach(entry => {
    if (!entry.isIntersecting) return;
    entry.target.classList.add("is-in");
    revealer.unobserve(entry.target);
  }), { rootMargin: REVEAL_MARGIN });
  nodes.forEach(node => revealer.observe(node));
}

function showLevel(rows, input, inputs) {
  const changed = [];
  rows.forEach(row => {
    const node = row.querySelector("[data-member-price]");
    const text = JSON.parse(row.dataset.memberPrices)[input.value];
    if (node.textContent === text) return;
    node.textContent = text;
    node.classList.remove("is-swap");
    changed.push(node);
  });
  input.closest(".lux-seg")?.style.setProperty("--seg-i", String(inputs.indexOf(input)));
  if (changed.length) requestAnimationFrame(() => changed.forEach(node => node.classList.add("is-swap")));
}

function prepareLevels(root) {
  const rows = [...root.querySelectorAll("[data-member-prices]")];
  const status = root.querySelector("[data-level-status]");
  const inputs = [...root.querySelectorAll("input[name='member-level']")];
  inputs.forEach(input => input.addEventListener("change", () => {
    showLevel(rows, input, inputs);
    if (status) status.textContent = "Уровень «" + input.dataset.levelTitle + "»: скидка " + input.dataset.levelDiscount + "%, цены выпускника пересчитаны.";
  }));
  const chosen = inputs.find(input => input.checked);
  if (chosen) showLevel(rows, chosen, inputs);
}

function keepRowsVisible(root) {
  const levels = root.querySelector(".lux-calc__levels");
  root.querySelector(".lux-progs")?.addEventListener("focusin", event => {
    const covered = levels.getBoundingClientRect().bottom - event.target.getBoundingClientRect().top;
    if (covered > 0) scrollBy({ top: -(covered + FOCUS_GAP), behavior: "instant" });
  });
}

export function prepareHome() {
  const root = document.querySelector(".lux-home");
  hero = root?.querySelector(".lux-hero") || null;
  heroStage = hero?.querySelector(".lux-hero__stage") || null;
  readers = hero ? [...hero.querySelectorAll(PROGRESS_READERS)] : [];
  painted = "";
  if (hero) {
    measureHero();
    farFrom = parseFloat(getComputedStyle(hero).getPropertyValue("--far")) || farFrom;
  }
  if (!root || root.dataset.homeReady) { requestHero(); return; }
  root.dataset.homeReady = "true";
  if (root.querySelector("[data-program-start]")) void import("./catalog.js").then(mod => mod.hidePastStarts(root));
  prepareReveal(root);
  prepareLevels(root);
  keepRowsVisible(root);
  requestHero();
}
