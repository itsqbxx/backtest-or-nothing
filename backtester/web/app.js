// Single-page frontend: the hash selects the view (#/strategia, #/wynik/<id>, #/historia).
"use strict";

const app = document.getElementById("app");

const routes = [
  { pattern: /^#\/strategia$/, view: "strategia", render: renderStrategy },
  { pattern: /^#\/wynik\/(\d+)$/, view: "historia", render: renderResult },
  { pattern: /^#\/historia(?:\/(\d+))?$/, view: "historia", render: renderHistory },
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
  currentChart?.remove();
  currentChart = null;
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
    el("ul", {}, items.map((item) => el("li", {}, toPolish(item)))));
}

// The API speaks English (like the code and the CLI); the page shows its messages in Polish.
// A message no pattern knows is shown as it is, never hidden.
const POLISH = [
  [/unknown indicator '(\w+)'; allowed: /g, "nieznany wskaźnik '$1'; dozwolone: "],
  [/unknown operator '(\w+)'; allowed: /g, "nieznany operator '$1'; dozwolone: "],
  [/unknown sizing type '(\w+)'; allowed: /g, "nieznany typ wielkości pozycji '$1'; dozwolone: "],
  [/unsupported timeframe '(\w+)'; allowed: /g, "nieobsługiwany interwał '$1'; dozwolone: "],
  [/unsupported direction '(\w+)'; allowed: /g, "nieobsługiwany kierunek '$1'; dozwolone: "],
  [/an operand needs exactly one of 'ind' or 'value'/g, "operand musi mieć dokładnie jedno z: 'ind' albo 'value'"],
  [/a constant 'value' takes no 'period'/g, "stała 'value' nie ma okresu 'period'"],
  [/'close' takes no 'period'/g, "'close' nie ma okresu 'period'"],
  [/'(\w+)' requires 'period' \(an integer >= 1\)/g, "'$1' wymaga okresu 'period' (liczba całkowita >= 1)"],
  [/'(\w+)' must not be null/g, "'$1' nie może być null"],
  [/equity_pct value must be at most 100, got ([\d.]+)/g, "% kapitału może wynosić najwyżej 100, a jest $1"],
  [/asset must be a Binance symbol in upper case, e\.g\. 'SOLUSDT'; got /g,
    "symbol musi być symbolem Binance wielkimi literami, np. 'SOLUSDT'; jest "],
  [/must be a date written as 'YYYY-MM-DD', got /g, "data musi mieć postać 'RRRR-MM-DD'; jest "],
  [/start ([\d-]+) must be before end ([\d-]+)/g, "początek $1 musi być przed końcem $2"],
  [/entry must contain at least one condition/g, "wejście musi mieć co najmniej jeden warunek"],
  [/exit must contain at least one condition unless stop_loss_pct is set/g,
    "wyjście musi mieć co najmniej jeden warunek, chyba że ustawiono stop loss"],
  [/sizing type 'risk_pct' requires stop_loss_pct/g, "wielkość pozycji '% ryzyka' wymaga stop lossa"],
  [/risk_pct ([\d.]+) with stop_loss_pct ([\d.]+) means a position of ([\d.]+)% of equity; above ([\d.]+)% needs leverage, which is not supported/g,
    "ryzyko $1% przy stopie $2% to pozycja $3% kapitału; powyżej $4% potrzebna jest dźwignia, która nie jest obsługiwana"],
  [/(stop_loss_pct|take_profit_pct|sizing type '\w+') is a Stage 4 feature and is not supported yet/g,
    "$1: ta funkcja pojawi się w Etapie 4 i nie jest jeszcze obsługiwana"],
  [/the window has (\d+) days; the limit is (\d+) days/g, "okres ma $1 dni; limit to $2 dni"],
  [/the window holds (\d+) (\w+) candles, more than the maximum (\d+); shorten the window or use a longer timeframe/g,
    "okres ma $1 świec $2, więcej niż limit $3; skróć okres albo wybierz dłuższy interwał"],
  [/the first window candle (.+?) is missing/g, "brakuje pierwszej świecy okresu ($1)"],
  [/is not closed yet \(closes at (.+?)\); choose an earlier end date/g,
    "nie jest jeszcze zamknięta (zamknie się $1); wybierz wcześniejszą datę końca"],
  [/first available candle is (.+?), after the start (.+)/g,
    "pierwsza dostępna świeca to $1, czyli po początku okresu $2"],
  [/Binance is unavailable: /g, "Binance jest niedostępny: "],
  [/no DeepSeek API key: set the DEEPSEEK_API_KEY environment variable/g,
    "brak klucza API DeepSeek: ustaw zmienną środowiskową DEEPSEEK_API_KEY"],
  [/the model returned an empty answer; try again or rephrase the text/g,
    "model zwrócił pustą odpowiedź; spróbuj ponownie albo przeformułuj opis"],
  [/DeepSeek API (error|request failed)/g, "błąd API DeepSeek"],
  [/run (\d+) not found/g, "nie ma uruchomienia nr $1"],
  [/Field required/g, "pole wymagane"],
  [/Input should be greater than or equal to ([\d.]+)/g, "wartość musi być >= $1"],
  [/Input should be greater than ([\d.]+)/g, "wartość musi być > $1"],
  [/Input should be less than ([\d.]+)/g, "wartość musi być < $1"],
  [/Input should be a valid (number|integer)/g, "to musi być liczba"],
  [/Input should be a valid string/g, "to musi być tekst"],
  [/Extra inputs are not permitted/g, "nieznane pole"],
];

function toPolish(message) {
  return POLISH.reduce((text, [pattern, replacement]) => text.replace(pattern, replacement), message);
}

// ---------------------------------------------------------------- strategy screen

// Settings the form edits. Entry and exit rules come from the text or the JSON editor only.
const FIELDS = [
  { path: "asset", label: "Symbol (Binance)", type: "text", placeholder: "np. SOLUSDT" },
  { path: "timeframe", label: "Interwał świec", type: "select", options: [
    ["15m", "15 minut (15m)"], ["30m", "30 minut (30m)"], ["1h", "1 godzina (1h)"],
    ["2h", "2 godziny (2h)"], ["4h", "4 godziny (4h)"], ["6h", "6 godzin (6h)"],
    ["8h", "8 godzin (8h)"], ["12h", "12 godzin (12h)"], ["1d", "dzienne (1d)"],
  ] },
  { path: "start", label: "Od", type: "date" },
  { path: "end", label: "Do (włącznie)", type: "date" },
  { path: "direction", label: "Kierunek", type: "select", options: [["long", "tylko długie (long)"]] },
  {
    path: "sizing.type", label: "Wielkość pozycji: typ", type: "select",
    options: [["equity_pct", "% kapitału"], ["risk_pct", "% ryzyka (wymaga stop lossa)"]],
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
  textIsSource: false,  // the rules came from this text (not from a hand-edited JSON)
  draft: null,        // the strategy JSON being edited
  fromSettings: new Set(),  // fields filled from the server settings and not edited since
  assumptions: [],
  unsupported: [],
  description: null,  // Polish read-back of the current draft, null while it is invalid
  errors: [],         // validation errors of the current draft
  busy: null,         // "translate" | "run" while a request is running
  runErrors: [],
  jsonOpen: false,    // whether the JSON editor is expanded
  // The run /api/parse made right after the translation (stored unapproved), or null.
  // draftKey is the draft it was computed from, to tell whether the user changed anything.
  autoRun: null,      // { run_id, status, metrics, errors, draftKey, approved }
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
    text, textIsSource: Boolean(text), draft: structuredClone(json), fromSettings: new Set(),
    assumptions: [],
    unsupported: [], description: null, errors: [], runErrors: [], autoRun: null,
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
    Object.assign(strategy, {
      draft: null, description: null, errors: data.errors || [], autoRun: null,
    });
  } else {
    Object.assign(strategy, {
      textIsSource: true,
      draft: data.draft,
      // "costs" filled as a whole marks both of its fields; editing one clears only that one.
      fromSettings: new Set(FIELDS.map((field) => field.path).filter((path) =>
        data.filled.includes(path) || data.filled.includes(path.split(".")[0]))),
      assumptions: data.assumptions,
      unsupported: data.unsupported,
      description: data.description,
      errors: data.errors,
      autoRun: data.run
        ? { ...data.run, draftKey: JSON.stringify(data.draft), approved: false }
        : null,
    });
  }
  renderStrategyView();
}

// True while the draft is exactly the strategy the automatic run computed.
function autoRunMatchesDraft() {
  const run = strategy.autoRun;
  return Boolean(run) && run.draftKey === JSON.stringify(strategy.draft);
}

async function approveAutoRun() {
  strategy.busy = "run";
  strategy.runErrors = [];
  renderStrategyView();
  const { ok, data } = await api("POST", `/api/runs/${strategy.autoRun.run_id}/approve`);
  strategy.busy = null;
  if (ok) {
    strategy.autoRun.approved = true;
    window.location.hash = `#/wynik/${data.run_id}`;
    return;
  }
  strategy.runErrors = data.errors || [];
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
    input_text: strategy.textIsSource ? strategy.text : null,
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
    ? [understandingCard(), autoRunCard(), settingsCard(), jsonCard(), runCard()]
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

// The result of the automatic run, shown before the user approves the strategy.
function autoRunCard() {
  const run = strategy.autoRun;
  if (!run) return null;
  if (run.status !== "ok") {
    return el("section", { class: "card" },
      notice("error", "Policzenie tej strategii się nie udało (zapisane w historii):", run.errors));
  }
  return el("section", { class: "card" },
    el("h2", {}, "Wynik ", run.approved
      ? el("span", { class: "badge ok" }, "zatwierdzony")
      : el("span", { class: "badge check" }, "niezatwierdzony")),
    el("p", { class: "muted small" },
      "Policzony od razu po tłumaczeniu i zapisany w historii jako niezatwierdzony. ",
      "Przeczytaj opis powyżej: jeśli to Twoja strategia, zatwierdź ją."),
    metricCards(run.metrics, JSON.parse(run.draftKey).initial_capital),
    autoRunMatchesDraft()
      ? null
      : notice("warn", "Zmieniłeś strategię:", [
        "ten wynik dotyczy wersji sprzed zmian i zostaje w historii jako niezatwierdzony; " +
        "„Zatwierdź i uruchom” policzy nową wersję."]),
    el("a", { href: `#/wynik/${run.run_id}` }, "Wykres i transakcje →"));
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
    errors.map((error) => el("div", { class: "field-error" }, toPolish(error))));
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
            // The rules now come from the JSON, so the text no longer describes this strategy.
            strategy.textIsSource = false;
          } catch {
            error.textContent = "To nie jest poprawny obiekt JSON.";
          }
        },
      }, "Zastosuj JSON")));
}

function runCard() {
  const blocked = strategy.unsupported.length > 0 || !strategy.description;
  const busy = strategy.busy === "run";
  // Unchanged since the automatic run: approving marks that run, nothing is computed again.
  const approveOnly = autoRunMatchesDraft() && strategy.autoRun.status === "ok";
  let label = approveOnly ? "Zatwierdź" : "Zatwierdź i uruchom";
  if (busy) label = approveOnly ? "Zatwierdzam…" : "Liczę… (pobieranie danych może chwilę potrwać)";
  return el("section", { class: "card" },
    notice("error", approveOnly ? "Nie udało się zatwierdzić:" : "Nie udało się uruchomić:",
      strategy.runErrors),
    el("div", { class: "actions" },
      el("button", {
        disabled: blocked || busy || strategy.busy === "translate",
        onclick: approveOnly ? approveAutoRun : runBacktest,
      }, label),
      blocked ? el("span", { class: "muted small" },
        "Najpierw popraw strategię: opis powyżej musi być kompletny.") : null));
}

// ---------------------------------------------------------------- other screens

// ---------------------------------------------------------------- result screen

const number2 = new Intl.NumberFormat("pl-PL", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const price = new Intl.NumberFormat("pl-PL", { maximumSignificantDigits: 8 });

function pct(value) {
  return `${value > 0 ? "+" : ""}${number2.format(value)} %`;
}

function day(seconds) {
  return new Date(seconds * 1000).toLocaleDateString("pl-PL", { timeZone: "UTC" });
}

// Candle length in seconds, for the intervals the schema allows.
const TIMEFRAME_SECONDS = {
  "15m": 900, "30m": 1800, "1h": 3600, "2h": 7200, "4h": 14400,
  "6h": 21600, "8h": 28800, "12h": 43200, "1d": 86400,
};

// A candle time: the day for daily candles, the day and the UTC hour for shorter ones.
function moment(seconds, timeframe) {
  if (timeframe === "1d") return day(seconds);
  const time = new Date(seconds * 1000).toLocaleTimeString("pl-PL",
    { timeZone: "UTC", hour: "2-digit", minute: "2-digit" });
  return `${day(seconds)} ${time}`;
}

function signClass(value) {
  return value > 0 ? "up" : value < 0 ? "down" : "";
}

let currentChart = null;  // removed when the view changes

async function renderResult(runId) {
  app.append(el("h1", {}, `Wynik #${runId}`), el("p", { class: "loading" }, "Wczytuję wynik…"));
  const { ok, data } = await api("GET", `/api/runs/${runId}`);
  if (window.location.hash !== `#/wynik/${runId}`) return;  // the user moved on meanwhile
  app.replaceChildren(el("h1", {}, `Wynik #${runId}`));
  if (!ok) {
    app.append(notice("error", "Nie udało się wczytać wyniku:", data.errors));
    return;
  }
  const run = data;
  const s = run.strategy;
  app.append(el("p", { class: "muted" },
    `${s.asset} · ${s.timeframe} · ${s.start} – ${s.end} · uruchomiono `,
    new Date(run.created_at).toLocaleString("pl-PL")));
  if (run.input_text) app.append(el("p", { class: "muted small" }, `Opis: „${run.input_text}”`));
  if (s.timeframe !== "1d") app.append(el("p", { class: "muted small" }, "Godziny w UTC."));
  const unapproved = run.status === "ok" && !run.approved;
  if (unapproved) app.append(await approvalNotice(run));
  if (window.location.hash !== `#/wynik/${runId}`) return;
  const rerunErrors = el("div");
  const actions = el("div", {},
    rerunErrors,
    el("div", { class: "actions" },
      // An unapproved strategy is approved first; running it again would skip that check.
      unapproved ? null
        : el("button", { onclick: (event) => rerun(run, event.target, rerunErrors) }, "Uruchom ponownie"),
      el("button", { class: "secondary", onclick: () => openStrategy(run.strategy, run.input_text || "") },
        "Otwórz w edytorze")));
  if (run.status !== "ok") {
    app.append(notice("error", "Ten backtest się nie udał:", [run.error]), actions);
    return;
  }
  const result = run.result;
  const chartBox = el("div", { class: "chart" });
  for (const warning of [gapsNotice(result.data_gaps || [], s.timeframe), bothLevelsNotice(result.trades, result.metrics)]) {
    if (warning) app.append(warning);
  }
  app.append(
    metricCards(result.metrics, s.initial_capital),
    el("section", { class: "card" }, chartLegend(result), chartBox),
    tradesTable(result.trades, s.timeframe),
    actions,
  );
  currentChart = drawChart(chartBox, result, s.timeframe);
}

// "1 świecy", "3 świec", "5 świec": the genitive after "brak".
function candlesWord(n) {
  return `${n} ${n === 1 ? "świecy" : "świec"}`;
}

// Binance has no candles for some stretches (exchange outages); the engine joins the candles
// around a gap as if they were consecutive, so the result is shown with this warning.
function gapsNotice(gaps, timeframe) {
  if (gaps.length === 0) return null;
  const shown = gaps.slice(0, 5).map((gap) =>
    `${moment(gap.after, timeframe)} → ${moment(gap.before, timeframe)}: brak ${candlesWord(gap.missing_candles)}`);
  if (gaps.length > 5) shown.push(`…i jeszcze ${gaps.length - 5}`);
  return el("div", { class: "notice warn" },
    el("strong", {}, `Luki w danych Binance (${gaps.length}). `),
    "Świece przed i po luce są liczone jako kolejne, więc wskaźniki i wynik mogą się różnić od danych bez przerw.",
    el("ul", {}, shown.map((item) => el("li", {}, item))));
}

// For a run stored right after a translation: the read-back to check, and the approve button.
async function approvalNotice(run) {
  const { ok, data } = await api("POST", "/api/describe", { strategy: run.strategy });
  const errorBox = el("div");
  const button = el("button", {
    onclick: async () => {
      button.disabled = true;
      button.textContent = "Zatwierdzam…";
      const answer = await api("POST", `/api/runs/${run.id}/approve`);
      if (answer.ok) {
        route();  // draw the screen again, now approved
        return;
      }
      button.disabled = false;
      button.textContent = "Zatwierdź";
      errorBox.replaceChildren(notice("error", "Nie udało się zatwierdzić:", answer.data.errors));
    },
  }, "Zatwierdź");
  return el("section", { class: "notice warn" },
    el("strong", {}, "Niezatwierdzone. "),
    "Ten wynik policzono od razu po tłumaczeniu. Model mógł źle zrozumieć opis: sprawdź, ",
    "czy to Twoja strategia, i zatwierdź ją.",
    ok ? el("pre", { class: "readback" }, data.description)
      : notice("error", "Nie udało się wczytać opisu:", data.errors),
    errorBox,
    el("div", { class: "actions" }, button));
}

function metricCards(metrics, initialCapital) {
  const card = (label, value, className = "") =>
    el("div", { class: "metric" }, el("div", { class: "muted small" }, label),
      el("div", { class: `metric-value ${className}` }, value));
  return el("section", { class: "metrics" },
    card("Zwrot strategii", pct(metrics.total_return_pct), signClass(metrics.total_return_pct)),
    card("Kup i trzymaj", pct(metrics.buy_and_hold_pct), signClass(metrics.buy_and_hold_pct)),
    card("Maks. obsunięcie", pct(metrics.max_drawdown_pct), signClass(metrics.max_drawdown_pct)),
    card("Transakcje", String(metrics.num_trades)),
    card(`Kapitał końcowy (start ${price.format(initialCapital)})`, number2.format(metrics.final_equity)));
}

const LINE_COLORS = ["#f7a21b", "#2962ff", "#ab47bc", "#26c6da", "#ec407a", "#9ccc65"];

function chartLegend(result) {
  return el("div", { class: "legend small" },
    Object.keys(result.indicators).map((label, i) =>
      el("span", {}, el("i", { style: `background:${LINE_COLORS[i % LINE_COLORS.length]}` }),
        label.toUpperCase())),
    el("span", {}, el("b", { class: "up" }, "▲"), " kupno"),
    el("span", {}, el("b", { class: "down" }, "▼"), " sprzedaż"),
    result.trades.some((trade) => trade.stop_price != null)
      ? el("span", {}, el("b", { class: "down" }, "- -"), " stop loss") : null,
    result.trades.some((trade) => trade.take_profit_price != null)
      ? el("span", {}, el("b", { class: "up" }, "- -"), " take profit") : null,
    el("span", { class: "muted" }, "dolny panel: kapitał"));
}

function drawChart(container, result, timeframe) {
  const css = getComputedStyle(document.documentElement);
  const color = (name) => css.getPropertyValue(name).trim();
  const LC = window.LightweightCharts;
  const chart = LC.createChart(container, {
    autoSize: true,
    layout: {
      background: { type: "solid", color: color("--surface") },
      textColor: color("--muted"),
      panes: { separatorColor: color("--border") },
    },
    grid: { vertLines: { color: color("--border") }, horzLines: { color: color("--border") } },
    rightPriceScale: { borderColor: color("--border") },
    // A tiny minimum bar spacing lets fitContent show the whole window, even 50 000 candles.
    timeScale: { borderColor: color("--border"), timeVisible: timeframe !== "1d", minBarSpacing: 0.001 },
    localization: { locale: "pl-PL", priceFormatter: (value) => price.format(value) },
  });

  const candles = chart.addSeries(LC.CandlestickSeries, {
    upColor: color("--up"), downColor: color("--down"), borderVisible: false,
    wickUpColor: color("--up"), wickDownColor: color("--down"),
  });
  candles.setData(result.candles);
  // The default bottom margin pushes a price axis well below zero on a long uptrend.
  candles.priceScale().applyOptions({ scaleMargins: { top: 0.1, bottom: 0.05 } });

  Object.entries(result.indicators).forEach(([label, points], i) => {
    const line = chart.addSeries(LC.LineSeries, {
      color: LINE_COLORS[i % LINE_COLORS.length], lineWidth: 2,
      priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
    });
    line.setData(points);
  });

  drawLevels(chart, LC, result, color);

  LC.createSeriesMarkers(candles, result.markers.map((marker) => {
    const buy = marker.side === "buy";
    return {
      time: marker.time,
      position: buy ? "belowBar" : "aboveBar",
      color: buy ? color("--up") : color("--down"),
      shape: buy ? "arrowUp" : "arrowDown",
    };
  }));

  // Equity in a second pane: it shares the time axis, so scrolling and zooming stay in sync.
  const equity = chart.addSeries(LC.AreaSeries, {
    lineColor: color("--accent"), topColor: `${color("--accent")}55`,
    bottomColor: `${color("--accent")}05`, lineWidth: 2, priceLineVisible: false,
  }, 1);
  equity.setData(result.equity);
  chart.panes()[0].setStretchFactor(3);

  chart.timeScale().fitContent();
  return chart;
}

const EXIT_REASONS = {
  exit_signal: "sygnał wyjścia",
  stop_loss: "stop loss",
  take_profit: "take profit",
  end_of_window: "koniec okresu",
};
// Trades whose exit candle reached both levels (rule 19). Since engine 1.2.0 the 1m candles of
// that candle decide which came first ("1m"); "same_minute" means both in one minute, and a
// missing value (a run from an older engine) means no 1m candles: both assume the stop loss.
const BOTH_LEVELS_HINT = {
  "1m": "Świeca dotknęła i stop lossa, i take profitu; świece 1m pokazały, który był pierwszy.",
  same_minute: "Świeca dotknęła obu poziomów, a świece 1m też: w tej samej minucie. "
    + "Przyjęto stop loss (ostrożniej).",
  assumed: "Świeca dotknęła i stop lossa, i take profitu; z samej świecy nie widać, "
    + "który był pierwszy, więc przyjęto stop loss (ostrożniej).",
};

function levelsResolution(trade) {
  return trade.levels_resolution || "assumed";
}

// "20:16" (UTC): the minute that decided which level came first.
function minuteTime(seconds) {
  return new Date(seconds * 1000).toLocaleTimeString("pl-PL",
    { timeZone: "UTC", hour: "2-digit", minute: "2-digit" });
}

function bothLevelsBadge(trade) {
  if (!trade.both_levels_hit) return null;
  const resolution = levelsResolution(trade);
  const text = resolution === "1m"
    ? `${trade.exit_reason === "take_profit" ? "najpierw TP" : "najpierw stop"} o `
      + `${minuteTime(trade.resolution_minute)} (1m)`
    : resolution === "same_minute" ? "stop i TP w 1 minucie" : "stop i TP w 1 świecy";
  return el("span", { class: resolution === "1m" ? "badge ok" : "badge check",
    title: BOTH_LEVELS_HINT[resolution] }, text);
}

function bothLevelsNotice(trades, metrics) {
  const flagged = trades.filter((trade) => trade.both_levels_hit);
  if (flagged.length === 0) return null;
  const count = (resolution) => flagged.filter((t) => levelsResolution(t) === resolution).length;
  const decided = flagged.filter((t) => levelsResolution(t) === "1m");
  const takeFirst = decided.filter((t) => t.exit_reason === "take_profit").length;
  const parts = [];
  if (decided.length) {
    parts.push(`Rozstrzygnięto na świecach 1m: ${decided.length} (najpierw take profit: `
      + `${takeFirst}, najpierw stop loss: ${decided.length - takeFirst}).`);
  }
  if (count("same_minute")) {
    parts.push(`Oba poziomy w tej samej minucie: ${count("same_minute")}; przyjęto stop loss.`);
  }
  if (count("assumed")) {
    parts.push(`Bez świec 1m (wynik ze starszej wersji silnika): ${count("assumed")}; `
      + "przyjęto stop loss, rzeczywisty wynik może być lepszy.");
  }
  const stopFirst = metrics.stop_first_return_pct;
  if (stopFirst != null && stopFirst !== metrics.total_return_pct) {
    parts.push(`Gdyby zawsze przyjmować stop loss (jak przed rozstrzyganiem na 1m), zwrot `
      + `wyniósłby ${pct(stopFirst)}.`);
  }
  return el("div", { class: decided.length === flagged.length ? "notice info" : "notice warn" },
    el("strong", {}, `Stop loss i take profit w jednej świecy: ${flagged.length}. `),
    parts.join(" "), " Te transakcje są oznaczone w tabeli.");
}

// Stop loss and take profit of each trade as a dashed line from its entry to its exit. A
// point's color applies to the segment that starts at it (whitespace does not break a line in
// lightweight-charts 5), so the exit point is transparent: no line joins two trades.
function drawLevels(chart, LC, result, color) {
  for (const [key, cssColor] of [["stop_price", "--down"], ["take_profit_price", "--up"]]) {
    const points = [];
    for (const trade of result.trades) {
      if (trade[key] == null) continue;
      // The engine never enters on an exit candle (one action per candle), so times increase.
      points.push({ time: trade.entry_time, value: trade[key] },
        { time: trade.exit_time, value: trade[key], color: "transparent" });
    }
    if (points.length === 0) continue;
    const line = chart.addSeries(LC.LineSeries, {
      color: color(cssColor), lineWidth: 1, lineStyle: LC.LineStyle.Dashed,
      priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
    });
    line.setData(points);
  }
}

function tradesTable(trades, timeframe) {
  if (trades.length === 0) {
    return el("section", { class: "card" }, el("p", { class: "muted" }, "Brak transakcji w tym okresie."));
  }
  const candle = TIMEFRAME_SECONDS[timeframe];
  const rows = trades.map((trade, i) => el("tr", {
    class: "clickable",
    title: "Pokaż na wykresie",
    onclick: () => {
      // Show the trade with some context around it.
      const margin = Math.max(5 * candle, (trade.exit_time - trade.entry_time) / 2);
      currentChart?.timeScale().setVisibleRange({
        from: trade.entry_time - margin, to: trade.exit_time + margin,
      });
      document.querySelector(".chart")?.closest(".card")
        ?.scrollIntoView({ behavior: "smooth", block: "start" });
    },
  },
    el("td", {}, String(i + 1)),
    el("td", {}, moment(trade.entry_time, timeframe)),
    el("td", { class: "num" }, price.format(trade.entry_price)),
    el("td", {}, moment(trade.exit_time, timeframe)),
    el("td", { class: "num" }, price.format(trade.exit_price)),
    el("td", { class: `num ${signClass(trade.return_pct)}` }, pct(trade.return_pct)),
    el("td", { class: "muted" }, EXIT_REASONS[trade.exit_reason] || trade.exit_reason,
      bothLevelsBadge(trade))));
  return el("section", { class: "card" },
    el("h2", {}, "Transakcje"),
    el("p", { class: "muted small" }, "Kliknij wiersz, żeby zobaczyć transakcję na wykresie. Zwrot po kosztach.",
      // The table shows a candle's open time, like the chart; the fill is at its close.
      timeframe === "1d" ? "" : " Godzina to otwarcie świecy (UTC); transakcja zapada na jej zamknięciu."),
    el("div", { class: "table-wrap" },
      el("table", {},
        el("thead", {}, el("tr", {},
          [["#"], ["Wejście"], ["Cena", "num"], ["Wyjście"], ["Cena", "num"], ["Zwrot", "num"],
            ["Powód"]].map(([h, className]) => el("th", { class: className }, h)))),
        el("tbody", {}, rows))));
}

// Runs the stored strategy again as a new run (same JSON; data or engine may have changed).
async function rerun(run, button, errorBox) {
  button.disabled = true;
  button.textContent = "Liczę…";
  const { ok, data } = await api("POST", "/api/backtest", {
    strategy: run.strategy,
    input_text: run.input_text,
  });
  if (ok) {
    window.location.hash = `#/wynik/${data.run_id}`;
    return;
  }
  button.disabled = false;
  button.textContent = "Uruchom ponownie";
  errorBox.replaceChildren(notice("error", "Nie udało się uruchomić ponownie:", data.errors));
}

// ---------------------------------------------------------------- history screen

const HISTORY_PAGE = 20;

async function renderHistory(pageParam) {
  const page = Math.max(1, Number(pageParam || 1));
  const hash = window.location.hash;
  app.append(el("h1", {}, "Historia"), el("p", { class: "loading" }, "Wczytuję historię…"));
  const { ok, data } = await api(
    "GET", `/api/runs?limit=${HISTORY_PAGE}&offset=${(page - 1) * HISTORY_PAGE}`);
  if (window.location.hash !== hash) return;  // the user moved on meanwhile
  app.replaceChildren(el("h1", {}, "Historia"));
  if (!ok) {
    app.append(notice("error", "Nie udało się wczytać historii:", data.errors));
    return;
  }
  if (data.total === 0) {
    app.append(el("section", { class: "card" },
      el("p", {}, "Nie ma jeszcze żadnych uruchomień."),
      el("a", { href: "#/strategia" }, "Opisz pierwszą strategię →")));
    return;
  }
  const pages = Math.ceil(data.total / HISTORY_PAGE);
  if (data.runs.length === 0) {
    window.location.hash = `#/historia/${pages}`;  // e.g. an old link past the last page
    return;
  }
  const first = (page - 1) * HISTORY_PAGE + 1;
  app.append(el("section", { class: "card" },
    el("div", { class: "table-wrap" },
      el("table", {},
        el("thead", {}, el("tr", {},
          [["#"], ["Uruchomiono"], ["Symbol"], ["Okres", "wide"], ["Zwrot", "num"],
            ["Transakcje", "num wide"], ["Status"]]
            .map(([h, className]) => el("th", { class: className }, h)))),
        el("tbody", {}, data.runs.map(historyRow)))),
    el("div", { class: "actions pager" },
      el("button", {
        class: "secondary", disabled: page <= 1,
        onclick: () => { window.location.hash = `#/historia/${page - 1}`; },
      }, "← Nowsze"),
      el("span", { class: "muted small" },
        `${first}–${first + data.runs.length - 1} z ${data.total}`),
      el("button", {
        class: "secondary", disabled: page >= pages,
        onclick: () => { window.location.hash = `#/historia/${page + 1}`; },
      }, "Starsze →"))));
}

function historyRow(run) {
  const s = run.strategy;
  const metrics = run.summary;
  return el("tr", {
    class: "clickable",
    title: run.status === "ok" ? "Pokaż wynik" : toPolish(run.error),
    onclick: () => { window.location.hash = `#/wynik/${run.id}`; },
  },
    el("td", {}, String(run.id)),
    el("td", { class: "when" }, new Date(run.created_at).toLocaleString("pl-PL")),
    el("td", {}, s.asset ?? "?"),
    el("td", { class: "wide" }, `${s.start} – ${s.end}`),
    el("td", { class: `num ${metrics ? signClass(metrics.total_return_pct) : ""}` },
      metrics ? pct(metrics.total_return_pct) : "–"),
    el("td", { class: "num wide" }, metrics ? String(metrics.num_trades) : "–"),
    el("td", {}, run.status === "ok"
      ? el("span", { class: "muted" }, "OK")
      : el("span", { class: "badge missing" }, "błąd"),
    run.approved ? null : [" ", el("span", {
      class: "badge check", title: "Policzone od razu po tłumaczeniu, jeszcze niezatwierdzone",
    }, "niezatwierdzone")]));
}

window.addEventListener("hashchange", route);
route();
