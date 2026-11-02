import { vi } from "vitest";

// Replaces fetch: each request gets the answer `respond` gives for its path. Returns the
// mock, so a test can check which paths were asked.
export function fakeApi(respond: (path: string) => { status?: number; body: unknown }) {
  const fetchMock = vi.fn(async (path: string) => {
    const { status = 200, body } = respond(path);
    return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}
