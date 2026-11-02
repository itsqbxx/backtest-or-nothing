import { describe, expect, it } from "vitest";

import { sectionOf } from "./components/Layout";
import { legacyUrl } from "./components/LegacyRedirect";
import { formatPct, signClass } from "./format";

describe("formatPct", () => {
  it("writes two decimals with a comma and a sign on gains", () => {
    expect(formatPct(12.3, "pl-PL")).toBe("+12,30 %");
    expect(formatPct(-13.956, "pl-PL")).toBe("-13,96 %");
    expect(formatPct(0, "pl-PL")).toBe("0,00 %");
  });
});

describe("signClass", () => {
  it("colors gains and losses", () => {
    expect([signClass(1), signClass(-1), signClass(0)]).toEqual(["up", "down", ""]);
  });
});

describe("sectionOf", () => {
  it("marks the top-bar entry a screen belongs to", () => {
    expect(sectionOf("/historia/2")).toBe("history");
    expect(sectionOf("/wynik/12")).toBe("history");
    expect(sectionOf("/przeszukaj/12")).toBe("searches");
    expect(sectionOf("/przeszukanie/3")).toBe("searches");
    expect(sectionOf("/strategia")).toBe("strategy");
    expect(sectionOf("/historiaX")).toBe("strategy");
  });
});

describe("legacyUrl", () => {
  it("keeps the hash address in the previous frontend", () => {
    expect(legacyUrl("/wynik/12", "")).toBe("/#/wynik/12");
  });
});
