import { useSyncExternalStore } from "react";

// The theme lives on <html data-theme> and in localStorage under THEME_KEY, shared with the
// previous frontend (same origin). index.html applies the stored choice before the first paint.
export const THEME_KEY = "theme";
export type Theme = "dark" | "light";

export function currentTheme(): Theme {
  return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}

export function setTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
  try {
    localStorage.setItem(THEME_KEY, theme);
  } catch {
    // Storage can be blocked; the choice then lasts until the page is closed.
  }
}

function subscribe(onChange: () => void): () => void {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  return () => observer.disconnect();
}

// The current theme, updated when it changes (charts read their colors from CSS, so they
// redraw on a change).
export function useTheme(): Theme {
  return useSyncExternalStore(subscribe, currentTheme);
}
