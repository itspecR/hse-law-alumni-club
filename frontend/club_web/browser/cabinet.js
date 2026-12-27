import { focusHeading } from "./focus.js";

const CABINET_SECTIONS = ["club-overview", "orders", "achievements", "community", "points"];
let cabinetSectionOpened = false;

function cabinetTabs(path) {
  return path === "/lk" ? document.querySelector(".cabinet-tabs") : null;
}

function revealTab(link) {
  const strip = link.parentElement;
  const left = link.offsetLeft - strip.offsetLeft;
  if (left < strip.scrollLeft || left + link.offsetWidth > strip.scrollLeft + strip.clientWidth) strip.scrollLeft = left - (strip.clientWidth - link.offsetWidth) / 2;
}

function showCabinetSection(section, path) {
  for (const link of cabinetTabs(path)?.querySelectorAll("a[href^='#']") || []) {
    if (link.hash.slice(1) !== section) { link.removeAttribute("aria-current"); continue; }
    link.setAttribute("aria-current", "true");
    revealTab(link);
  }
  for (const panel of document.querySelectorAll(".cabinet-panel")) panel.hidden = panel.id !== section;
}

export function openCabinetSection(path) {
  const tabs = cabinetTabs(path);
  if (!tabs) return;
  document.querySelector(".cabinet-panels")?.classList.add("is-tabbed");
  const requested = location.hash.slice(1) || new URLSearchParams(location.search).get("section");
  const deepLink = CABINET_SECTIONS.includes(requested);
  showCabinetSection(deepLink ? requested : CABINET_SECTIONS[0], path);
  if (cabinetSectionOpened || !deepLink) return;
  tabs.scrollIntoView({ block: "start", behavior: "instant" });
  cabinetSectionOpened = true;
}

export function switchCabinetSection(event, path) {
  const link = event.target.closest?.("a[href^='#']");
  const tabs = cabinetTabs(path);
  const section = link?.hash.slice(1);
  if (!tabs || !CABINET_SECTIONS.includes(section)) return;
  event.preventDefault();
  history.replaceState(history.state, "", link.hash);
  showCabinetSection(section, path);
  if (link.closest(".cabinet-tabs")) return;
  tabs.scrollIntoView({ block: "start", behavior: "instant" });
  focusHeading(document.getElementById(section));
}
