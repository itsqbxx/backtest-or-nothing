// Single-page frontend: the hash selects the view (#/strategia, #/wynik/<id>, #/historia).
"use strict";

const app = document.getElementById("app");

const routes = [
  { pattern: /^#\/strategia$/, view: "strategia", render: renderStrategy },
  { pattern: /^#\/wynik\/(\d+)$/, view: "historia", render: renderResult },
  { pattern: /^#\/historia$/, view: "historia", render: renderHistory },
];

function route() {
  const hash = window.location.hash || "#/strategia";
  const match = routes.find((r) => r.pattern.test(hash));
  if (!match) {
    window.location.hash = "#/strategia";
    return;
  }
  document.querySelectorAll(".topbar nav a").forEach((link) => {
    link.classList.toggle("active", link.dataset.view === match.view);
  });
  app.replaceChildren();
  match.render(...hash.match(match.pattern).slice(1));
}

// Small DOM helper: el("p", {class: "muted"}, "text", childNode, ...).
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value);
  }
  node.append(...children.flat().filter((child) => child !== null && child !== undefined));
  return node;
}

function renderStrategy() {
  app.append(el("h1", {}, "Strategia"), el("p", { class: "muted" }, "Wkrótce."));
}

function renderResult(runId) {
  app.append(el("h1", {}, `Wynik #${runId}`), el("p", { class: "muted" }, "Wkrótce."));
}

function renderHistory() {
  app.append(el("h1", {}, "Historia"), el("p", { class: "muted" }, "Wkrótce."));
}

window.addEventListener("hashchange", route);
route();
