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
    if (value === false || value === null || value === undefined) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "value") node.value = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter((child) => child !== null && child !== undefined));
  return node;
}

// Calls the API; never throws. Returns {ok, status, data} where data.errors lists problems.
async function api(method, path, body) {
  try {
    const response = await fetch(path, {
      method,
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const data = await response.json().catch(() => ({ errors: [`HTTP ${response.status}`] }));
    return { ok: response.ok, status: response.status, data };
  } catch {
    return { ok: false, status: 0, data: { errors: ["Brak połączenia z serwerem."] } };
  }
}

function notice(kind, title, items) {
  if (!items || items.length === 0) return null;
  return el("div", { class: `notice ${kind}` },
    el("strong", {}, title),
    el("ul", {}, items.map((item) => el("li", {}, item))));
}

// ---------------------------------------------------------------- strategy screen

// Settings the form edits. Entry and exit rules come from the text or the JSON editor only.
const FIELDS = [
  { path: "asset", label: "Symbol (Binance)", type: "text", placeholder: "np. SOLUSDT" },
  { path: "timeframe", label: "Interwał świec", type: "select", options: [["1d", "dzienne (1d)"]] },
  { path: "start", label: "Od", type: "date" },
  { path: "end", label: "Do (włącznie)", type: "date" },
  { path: "direction", label: "Kierunek", type: "select", options: [["long", "tylko długie (long)"]] },
  {
    path: "sizing.type", label: "Wielkość pozycji: typ", type: "select",
    options: [["equity_pct", "% kapitału"], ["risk_pct", "% ryzyka (Etap 4)"]],
  },
  { path: "sizing.value", label: "Wielkość pozycji (%)", type: "number" },
  { path: "initial_capital", label: "Kapitał początkowy", type: "number" },
  { path: "costs.fee_pct", label: "Prowizja (%)", type: "number" },
  { path: "costs.slippage_pct", label: "Poślizg (%)", type: "number" },
  { path: "stop_loss_pct", label: "Stop loss (%), puste = brak", type: "number", nullable: true },
  { path: "take_profit_pct", label: "Take profit (%), puste = brak", type: "number", nullable: true },
];

// Kept while the user moves between screens.
const strategy = {
  text: "",
  draft: null,        // the strategy JSON being edited
  fromSettings: new Set(),  // fields filled from the server settings and not edited since
  assumptions: [],
  unsupported: [],
  description: null,  // Polish read-back of the current draft, null while it is invalid
  errors: [],         // validation errors of the current draft
  busy: null,         // "translate" | "run" while a request is running
  runErrors: [],
  jsonOpen: false,    // whether the JSON editor is expanded
};
let describeCounter = 0;

function getPath(object, path) {
  return path.split(".").reduce((value, key) => (value == null ? undefined : value[key]), object);
}

function setPath(object, path, value) {
  const keys = path.split(".");
  const last = keys.pop();
  const parent = keys.reduce((node, key) => {
    if (typeof node[key] !== "object" || node[key] === null) node[key] = {};
    return node[key];
  }, object);
  if (value === undefined) delete parent[last];
  else parent[last] = value;
}

// Opens a strategy (e.g. from the history) in the editor.
function openStrategy(json, text = "") {
  Object.assign(strategy, {
    text, draft: structuredClone(json), fromSettings: new Set(), assumptions: [],
    unsupported: [], description: null, errors: [], runErrors: [],
  });
  window.location.hash = "#/strategia";
  refreshDescription();
}

async function translateText() {
  strategy.busy = "translate";
  strategy.runErrors = [];
  renderStrategyView();
  const { ok, data } = await api("POST", "/api/parse", { text: strategy.text });
  strategy.busy = null;
  if (!ok) {
    Object.assign(strategy, { draft: null, description: null, errors: data.errors || [] });
  } else {
    Object.assign(strategy, {
      draft: data.draft,
      // "costs" filled as a whole marks both of its fields; editing one clears only that one.
      fromSettings: new Set(FIELDS.map((field) => field.path).filter((path) =>
        data.filled.includes(path) || data.filled.includes(path.split(".")[0]))),
      assumptions: data.assumptions,
      unsupported: data.unsupported,
      description: data.description,
      errors: data.errors,
    });
  }
  renderStrategyView();
}

// Asks the server for the read-back of the current draft. Only the latest answer is used.
async function refreshDescription() {
  const ticket = ++describeCounter;
  const { ok, data } = await api("POST", "/api/describe", { strategy: strategy.draft });
  if (ticket !== describeCounter) return;
  strategy.description = ok ? data.description : null;
  strategy.errors = ok ? [] : data.errors || [];
  renderStrategyView();
}

let describeTimer = null;
function onFieldChange(field, raw) {
  let value;
  if (raw === "") value = field.nullable ? null : undefined;
  else if (field.type === "number") value = Number(raw);
  else if (field.path === "asset") value = raw.trim().toUpperCase();
  else value = raw;
  setPath(strategy.draft, field.path, value);
  strategy.fromSettings.delete(field.path);
  clearTimeout(describeTimer);
  describeTimer = setTimeout(refreshDescription, 300);
}

async function runBacktest() {
  strategy.busy = "run";
  strategy.runErrors = [];
  renderStrategyView();
  const { ok, data } = await api("POST", "/api/backtest", {
    strategy: strategy.draft,
    input_text: strategy.text || null,
  });
  strategy.busy = null;
  if (ok) {
    window.location.hash = `#/wynik/${data.run_id}`;
    return;
  }
  strategy.runErrors = data.errors || [];
  renderStrategyView();
}

function renderStrategy() {
  renderStrategyView();
}

function renderStrategyView() {
  if (!window.location.hash.startsWith("#/strategia") && window.location.hash !== "") return;
  // Keep the cursor where it was: re-rendering replaces the inputs.
  const focused = document.activeElement?.dataset?.path;
  const sections = strategy.draft
    ? [understandingCard(), settingsCard(), jsonCard(), runCard()]
    : [notice("error", "Nie udało się przetłumaczyć:", strategy.errors), jsonCard()];
  app.replaceChildren(el("h1", {}, "Strategia"), textCard(), ...sections.filter(Boolean));
  if (focused) app.querySelector(`[data-path="${focused}"]`)?.focus();
}

function textCard() {
  const busy = strategy.busy === "translate";
  return el("section", { class: "card" },
    el("label", { for: "strategy-text" }, el("strong", {}, "Opisz strategię własnymi słowami")),
    el("p", { class: "muted small" },
      "Np. „Kupuj SOL, gdy SMA 15 jest powyżej SMA 30, sprzedawaj, gdy jest poniżej.” ",
      "Opis może być w dowolnym języku."),
    el("textarea", {
      id: "strategy-text", rows: 4, maxlength: 2000, value: strategy.text,
      oninput: (event) => { strategy.text = event.target.value; },
    }),
    el("div", { class: "actions" },
      el("button", {
        disabled: busy || strategy.busy === "run",
        onclick: () => strategy.text.trim() && translateText(),
      }, busy ? "Tłumaczę…" : "Przetłumacz")));
}

function understandingCard() {
  return el("section", { class: "card" },
    el("h2", {}, "Jak to zrozumiałem"),
    notice("error", "Tego nie da się wyrazić w obecnym formacie strategii (uruchomienie zablokowane):",
      strategy.unsupported),
    notice("warn", "Założenia modelu, sprawdź je:", strategy.assumptions),
    strategy.description
      ? el("pre", { class: "readback" }, strategy.description)
      : el("p", { class: "muted" }, "Uzupełnij ustawienia poniżej, żeby zobaczyć pełny opis."),
    notice("error", "Do poprawienia:", generalErrors()));
}

// Validation errors whose path is not a form field; the others are shown under the field.
function generalErrors() {
  const paths = new Set(FIELDS.map((field) => field.path));
  return strategy.errors.filter((error) => !paths.has(error.split(": ")[0]));
}

function fieldErrors(path) {
  return strategy.errors
    .filter((error) => error.split(": ")[0] === path)
    .map((error) => error.slice(path.length + 2));
}

function settingsCard() {
  return el("section", { class: "card" },
    el("h2", {}, "Ustawienia"),
    el("p", { class: "muted small" },
      "„sprawdź” = wartość z domyślnych ustawień serwera, nie z Twojego opisu."),
    el("div", { class: "form-grid" }, FIELDS.map(fieldView)));
}

function fieldView(field) {
  const value = getPath(strategy.draft, field.path);
  const id = `field-${field.path.replace(".", "-")}`;
  const fromSettings = strategy.fromSettings.has(field.path);
  const missing = value === undefined;
  // An empty field already shows the "brak" badge; the validator's "Field required" repeats it.
  const errors = fieldErrors(field.path).filter((error) => !(missing && error === "Field required"));
  const common = {
    id, "data-path": field.path,
    class: missing || errors.length ? "invalid" : null,
    onchange: (event) => onFieldChange(field, event.target.value),
  };
  let input;
  if (field.type === "select") {
    input = el("select", common,
      missing ? el("option", { value: "" }, "— wybierz —") : null,
      field.options.map(([optionValue, label]) =>
        el("option", { value: optionValue, selected: value === optionValue }, label)));
  } else {
    input = el("input", {
      ...common, type: field.type, placeholder: field.placeholder,
      step: field.type === "number" ? "any" : null,
      value: value === null || value === undefined ? "" : String(value),
    });
  }
  return el("div", { class: "field" },
    el("label", { for: id }, field.label, " ",
      missing ? el("span", { class: "badge missing" }, "brak") : null,
      !missing && fromSettings ? el("span", { class: "badge check" }, "sprawdź") : null),
    input,
    errors.map((error) => el("div", { class: "field-error" }, error)));
}

function jsonCard() {
  const editor = el("textarea", {
    rows: 14, class: "mono",
    value: strategy.draft ? JSON.stringify(strategy.draft, null, 2) : "",
  });
  const error = el("div", { class: "field-error" });
  return el("details", {
    class: "card", open: strategy.jsonOpen,
    ontoggle: (event) => { strategy.jsonOpen = event.target.open; },
  },
    el("summary", {}, strategy.draft ? "Edytuj JSON (zaawansowane)" : "…albo wklej gotowy JSON strategii"),
    el("p", { class: "muted small" }, "Tu można zmienić także reguły wejścia i wyjścia."),
    editor,
    error,
    el("div", { class: "actions" },
      el("button", {
        class: "secondary",
        onclick: () => {
          try {
            const json = JSON.parse(editor.value);
            if (typeof json !== "object" || json === null || Array.isArray(json)) throw new Error();
            openStrategy(json, strategy.text);
          } catch {
            error.textContent = "To nie jest poprawny obiekt JSON.";
          }
        },
      }, "Zastosuj JSON")));
}

function runCard() {
  const blocked = strategy.unsupported.length > 0 || !strategy.description;
  const busy = strategy.busy === "run";
  return el("section", { class: "card" },
    notice("error", "Nie udało się uruchomić:", strategy.runErrors),
    el("div", { class: "actions" },
      el("button", { disabled: blocked || busy || strategy.busy === "translate", onclick: runBacktest },
        busy ? "Liczę… (pobieranie danych może chwilę potrwać)" : "Zatwierdź i uruchom"),
      blocked ? el("span", { class: "muted small" },
        "Najpierw popraw strategię: opis powyżej musi być kompletny.") : null));
}

// ---------------------------------------------------------------- other screens

function renderResult(runId) {
  app.append(el("h1", {}, `Wynik #${runId}`), el("p", { class: "muted" }, "Wkrótce."));
}

function renderHistory() {
  app.append(el("h1", {}, "Historia"), el("p", { class: "muted" }, "Wkrótce."));
}

window.addEventListener("hashchange", route);
route();
