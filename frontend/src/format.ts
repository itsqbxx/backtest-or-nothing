import { useTranslation } from "react-i18next";

import { DEFAULT_LANGUAGE, isLanguage, LOCALES } from "./i18n";

// The locale of the page language, for numbers and dates.
export function useLocale(): string {
  const { i18n } = useTranslation();
  return LOCALES[isLanguage(i18n.language) ? i18n.language : DEFAULT_LANGUAGE];
}

// "+12,30 %" in Polish: always two decimals and a sign on gains.
export function formatPct(value: number, locale: string): string {
  const text = new Intl.NumberFormat(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(value);
  return `${value > 0 ? "+" : ""}${text} %`;
}

// A stored time (ISO 8601) in the viewer's time zone.
export function formatDateTime(iso: string, locale: string): string {
  return new Date(iso).toLocaleString(locale);
}

export function signClass(value: number): string {
  return value > 0 ? "up" : value < 0 ? "down" : "";
}
