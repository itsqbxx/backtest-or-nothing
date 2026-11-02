import i18n from "i18next";
import { initReactI18next } from "react-i18next";

import { pl, type Resources } from "./pl";

// The page languages and the locale each formats numbers and dates with. A new language:
// a dictionary like pl.ts, an entry here, and its API message table (apiMessages.ts).
export const LOCALES = { pl: "pl-PL" } as const;
export type Language = keyof typeof LOCALES;
export const DEFAULT_LANGUAGE: Language = "pl";

declare module "i18next" {
  interface CustomTypeOptions {
    defaultNS: "translation";
    resources: { translation: Resources };
  }
}

void i18n.use(initReactI18next).init({
  resources: { pl: { translation: pl } },
  lng: DEFAULT_LANGUAGE,
  fallbackLng: DEFAULT_LANGUAGE,
  interpolation: { escapeValue: false }, // React escapes already
  initAsync: false, // the dictionaries are bundled, so the first render has its texts
});

export function isLanguage(value: string): value is Language {
  return Object.hasOwn(LOCALES, value);
}

export default i18n;
