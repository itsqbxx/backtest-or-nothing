import { useTranslation } from "react-i18next";
import { Link, Outlet, useLocation } from "react-router";

import { setTheme, useTheme } from "../theme";

type Section = "strategy" | "history" | "searches";

// The top-bar entry a screen belongs to: a result belongs to the history, a search form
// or result to the searches.
export function sectionOf(pathname: string): Section {
  if (/^\/(historia|wynik)(\/|$)/.test(pathname)) return "history";
  if (/^\/(przeszukania|przeszukaj|przeszukanie)(\/|$)/.test(pathname)) return "searches";
  return "strategy";
}

const NAV: readonly (readonly [Section, string])[] = [
  ["strategy", "/strategia"],
  ["history", "/historia"],
  ["searches", "/przeszukania"],
];

export function Layout() {
  const { t } = useTranslation();
  const section = sectionOf(useLocation().pathname);
  return (
    <>
      <header className="topbar">
        <Link className="brand" to="/strategia">
          Backtest or Nothing
        </Link>
        <nav>
          {NAV.map(([name, path]) => (
            <Link key={name} to={path} className={name === section ? "active" : undefined}>
              {t(`nav.${name}`)}
            </Link>
          ))}
        </nav>
        <ThemeSwitch />
      </header>
      <main id="app" aria-live="polite">
        <Outlet />
      </main>
      <footer className="footer">
        <p>{t("footer.disclaimer")}</p>
        <p className="muted">
          {t("footer.charts")}{" "}
          <a href="https://www.tradingview.com/" target="_blank" rel="noopener">
            TradingView Lightweight Charts™
          </a>{" "}
          {t("footer.chartsLicense")}
        </p>
      </footer>
    </>
  );
}

function ThemeSwitch() {
  const { t } = useTranslation();
  const light = useTheme() === "light";
  return (
    <button
      type="button"
      className="theme-switch"
      title={light ? t("theme.toDarkHint") : t("theme.toLightHint")}
      onClick={() => setTheme(light ? "dark" : "light")}
    >
      {light ? t("theme.toDark") : t("theme.toLight")}
    </button>
  );
}
