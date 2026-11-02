// Every text the page shows, in Polish. Another language is one more file of this shape
// (see Resources), registered in i18n/index.ts.
export const pl = {
  nav: {
    strategy: "Strategia",
    history: "Historia",
    searches: "Przeszukania",
  },
  footer: {
    disclaimer:
      "Wyniki pochodzą z testu na danych historycznych z Binance i nie są poradą inwestycyjną. " +
      "Wyniki z przeszłości nie gwarantują przyszłych zysków.",
    charts: "Wykresy:",
    chartsLicense: "(Apache License 2.0).",
  },
  legacy: {
    moving: "Ten ekran jest jeszcze w poprzedniej wersji strony; przechodzę do niej…",
  },
  history: {
    title: "Historia",
    loading: "Wczytuję historię…",
    loadFailed: "Nie udało się wczytać historii:",
    empty: "Nie ma jeszcze żadnych uruchomień.",
    describeFirst: "Opisz pierwszą strategię →",
    columns: {
      id: "#",
      createdAt: "Uruchomiono",
      asset: "Symbol",
      window: "Okres",
      return: "Zwrot",
      trades: "Transakcje",
      status: "Status",
    },
    showResult: "Pokaż wynik",
    ok: "OK",
    failed: "błąd",
    unapproved: "niezatwierdzone",
    unapprovedTitle: "Policzone od razu po tłumaczeniu, jeszcze niezatwierdzone",
    newer: "← Nowsze",
    older: "Starsze →",
    range: "{{first}}–{{last}} z {{total}}",
  },
};

export type Resources = typeof pl;
