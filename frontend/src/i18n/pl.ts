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
  theme: {
    toLight: "☀ Jasny",
    toDark: "☾ Ciemny",
    toLightHint: "Włącz jasny motyw",
    toDarkHint: "Włącz ciemny motyw",
  },
  result: {
    title: "Wynik #{{id}}",
    loading: "Wczytuję wynik…",
    loadFailed: "Nie udało się wczytać wyniku:",
    header: "{{asset}} · {{timeframe}} · {{start}} – {{end}} · uruchomiono {{createdAt}}",
    inputText: "Opis: „{{text}}”",
    utc: "Godziny w UTC.",
    failed: "Ten backtest się nie udał:",
    rerun: "Uruchom ponownie",
    rerunning: "Liczę…",
    rerunFailed: "Nie udało się uruchomić ponownie:",
    search: "Przeszukaj parametry",
    openInEditor: "Otwórz w edytorze (poprzednia wersja strony)",
    approval: {
      title: "Niezatwierdzone. ",
      body:
        "Ten wynik policzono od razu po tłumaczeniu. Model mógł źle zrozumieć opis: sprawdź, " +
        "czy to Twoja strategia, i zatwierdź ją.",
      describeFailed: "Nie udało się wczytać opisu:",
      approve: "Zatwierdź",
      approving: "Zatwierdzam…",
      approveFailed: "Nie udało się zatwierdzić:",
    },
    metrics: {
      return: "Zwrot strategii",
      buyAndHold: "Kup i trzymaj",
      maxDrawdown: "Maks. obsunięcie",
      trades: "Transakcje",
      finalEquity: "Kapitał końcowy (start {{capital}})",
    },
    legend: {
      buy: " kupno",
      sell: " sprzedaż",
      stopLoss: " stop loss",
      takeProfit: " take profit",
      equityPane: "dolny panel: kapitał",
    },
    gaps: {
      title: "Luki w danych Binance ({{count}}). ",
      body:
        "Świece przed i po luce są liczone jako kolejne, więc wskaźniki i wynik mogą się różnić " +
        "od danych bez przerw.",
      item: "{{after}} → {{before}}: brak {{missing}}",
      more: "…i jeszcze {{count}}",
      // The genitive after "brak": "brak 1 świecy", "brak 3 świec", "brak 5 świec".
      candles_one: "{{count}} świecy",
      candles_few: "{{count}} świec",
      candles_many: "{{count}} świec",
      candles_other: "{{count}} świec",
    },
    bothLevels: {
      title: "Stop loss i take profit w jednej świecy: {{count}}. ",
      decided:
        "Rozstrzygnięto na świecach 1m: {{count}} (najpierw take profit: {{takeFirst}}, " +
        "najpierw stop loss: {{stopFirst}}).",
      sameMinute: "Oba poziomy w tej samej minucie: {{count}}; przyjęto stop loss.",
      assumed:
        "Bez świec 1m (wynik ze starszej wersji silnika): {{count}}; przyjęto stop loss, " +
        "rzeczywisty wynik może być lepszy.",
      stopFirstReturn:
        "Gdyby zawsze przyjmować stop loss (jak przed rozstrzyganiem na 1m), zwrot wyniósłby {{value}}.",
      marked: " Te transakcje są oznaczone w tabeli.",
      badgeTakeFirst: "najpierw TP o {{minute}} (1m)",
      badgeStopFirst: "najpierw stop o {{minute}} (1m)",
      badgeSameMinute: "stop i TP w 1 minucie",
      badgeAssumed: "stop i TP w 1 świecy",
      hint1m: "Świeca dotknęła i stop lossa, i take profitu; świece 1m pokazały, który był pierwszy.",
      hintSameMinute:
        "Świeca dotknęła obu poziomów, a świece 1m też: w tej samej minucie. Przyjęto stop loss (ostrożniej).",
      hintAssumed:
        "Świeca dotknęła i stop lossa, i take profitu; z samej świecy nie widać, który był pierwszy, " +
        "więc przyjęto stop loss (ostrożniej).",
    },
    trades: {
      title: "Transakcje",
      none: "Brak transakcji w tym okresie.",
      hint: "Kliknij wiersz, żeby zobaczyć transakcję na wykresie. Zwrot po kosztach.",
      hintHours: " Godzina to otwarcie świecy (UTC); transakcja zapada na jej zamknięciu.",
      showOnChart: "Pokaż na wykresie",
      columns: {
        id: "#",
        entry: "Wejście",
        price: "Cena",
        exit: "Wyjście",
        return: "Zwrot",
        reason: "Powód",
      },
      reasons: {
        exit_signal: "sygnał wyjścia",
        stop_loss: "stop loss",
        take_profit: "take profit",
        end_of_window: "koniec okresu",
      },
    },
  },
};

export type Resources = typeof pl;
