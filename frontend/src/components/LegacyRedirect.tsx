import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import { useLocation } from "react-router";

// The same screen in the previous frontend (backtester/web, served at /), which uses the
// same hash addresses. Only while the screens move; removed with the old frontend.
export function legacyUrl(pathname: string, search: string): string {
  return `/#${pathname}${search}`;
}

// A screen not moved yet: go to it in the previous frontend.
export function LegacyRedirect() {
  const { t } = useTranslation();
  const { pathname, search } = useLocation();
  useEffect(() => {
    window.location.replace(legacyUrl(pathname, search));
  }, [pathname, search]);
  return <p className="loading">{t("legacy.moving")}</p>;
}
