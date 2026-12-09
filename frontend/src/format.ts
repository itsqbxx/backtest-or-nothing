import { useTranslation } from "react-i18next";

import { DEFAULT_LANGUAGE, isLanguage, LOCALES } from "./i18n";

// The locale of the page language, for numbers and dates.
export function useLocale(): string {
  const { i18n } = useTranslation();
  return LOCALES[isLanguage(i18n.language) ? i18n.language : DEFAULT_LANGUAGE];
}

// "+12,30 %" in Polish: always two decimals and a sign on gains.
export function formatPct(value: number, locale: string): string {
  return `${value > 0 ? "+" : ""}${formatNumber2(value, locale)} %`;
}

// "114 624,80": two decimals, for money.
export function formatNumber2(value: number, locale: string): string {
  return new Intl.NumberFormat(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(value);
}

// A price as the exchange gives it: up to 8 significant digits, no forced decimals.
export function formatPrice(value: number, locale: string): string {
  return new Intl.NumberFormat(locale, { maximumSignificantDigits: 8 }).format(value);
}

// A stored time (ISO 8601) in the viewer's time zone.
export function formatDateTime(iso: string, locale: string): string {
  return new Date(iso).toLocaleString(locale);
}

// A candle time (UNIX seconds, UTC): the day for daily candles, the day and the UTC hour for
// shorter ones.
export function formatMoment(seconds: number, timeframe: string | undefined, locale: string): string {
  const date = new Date(seconds * 1000);
  const day = date.toLocaleDateString(locale, { timeZone: "UTC" });
  if (timeframe === "1d") return day;
  return `${day} ${formatMinute(seconds, locale)}`;
}

// "20:16" (UTC).
export function formatMinute(seconds: number, locale: string): string {
  return new Date(seconds * 1000).toLocaleTimeString(locale, { timeZone: "UTC", hour: "2-digit", minute: "2-digit" });
}

// Candle length in seconds, for the intervals the schema allows.
export const TIMEFRAME_SECONDS: Record<string, number> = {
  "15m": 900,
  "30m": 1800,
  "1h": 3600,
  "2h": 7200,
  "4h": 14400,
  "6h": 21600,
  "8h": 28800,
  "12h": 43200,
  "1d": 86400,
};

export function signClass(value: number): string {
  return value > 0 ? "up" : value < 0 ? "down" : "";
}
