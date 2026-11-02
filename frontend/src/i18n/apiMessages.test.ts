import { describe, expect, it } from "vitest";

import { NO_CONNECTION } from "../api/client";
import { translateApiMessage } from "./apiMessages";

describe("translateApiMessage", () => {
  it("translates known API messages, keeping their values", () => {
    expect(translateApiMessage("entry[0].left.ind: unknown indicator 'wma'; allowed: close, sma", "pl")).toBe(
      "entry[0].left.ind: nieznany wskaźnik 'wma'; dozwolone: close, sma",
    );
    expect(translateApiMessage("run 7 not found", "pl")).toBe("nie ma uruchomienia nr 7");
    expect(translateApiMessage(NO_CONNECTION, "pl")).toBe("Brak połączenia z serwerem.");
  });

  it("shows an unknown message as it is", () => {
    expect(translateApiMessage("something new happened", "pl")).toBe("something new happened");
  });

  it("can translate the same message twice (patterns keep no state)", () => {
    const message = "search 3 not found";
    expect(translateApiMessage(message, "pl")).toBe(translateApiMessage(message, "pl"));
  });
});
