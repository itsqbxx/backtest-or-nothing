import { describe, expect, it, vi } from "vitest";

import { fakeApi } from "../test/fakeApi";
import { api, NO_CONNECTION } from "./client";

describe("api", () => {
  it("returns the data of a successful answer", async () => {
    const fetchMock = fakeApi(() => ({ body: { total: 0, runs: [] } }));
    expect(await api("GET", "/api/runs")).toEqual({ ok: true, status: 200, data: { total: 0, runs: [] } });
    expect(fetchMock).toHaveBeenCalledWith("/api/runs", { method: "GET", headers: {}, body: undefined });
  });

  it("sends a body as JSON", async () => {
    const fetchMock = fakeApi(() => ({ body: {} }));
    await api("POST", "/api/describe", { strategy: { asset: "SOLUSDT" } });
    expect(fetchMock).toHaveBeenCalledWith("/api/describe", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: '{"strategy":{"asset":"SOLUSDT"}}',
    });
  });

  it("returns the API's errors", async () => {
    fakeApi(() => ({ status: 404, body: { errors: ["run 7 not found"] } }));
    expect(await api("GET", "/api/runs/7")).toEqual({ ok: false, status: 404, errors: ["run 7 not found"] });
  });

  it("names the HTTP status when the answer is not JSON", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("Bad Gateway", { status: 502 })));
    expect(await api("GET", "/api/runs")).toEqual({ ok: false, status: 502, errors: ["HTTP 502"] });
  });

  it("reports a missing connection instead of throwing", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new TypeError("Failed to fetch");
      }),
    );
    expect(await api("GET", "/api/runs")).toEqual({ ok: false, status: 0, errors: [NO_CONNECTION] });
  });
});
