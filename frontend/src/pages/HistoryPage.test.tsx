import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import type { RunSummary } from "../api/types";
import { routes } from "../routes";
import { fakeApi } from "../test/fakeApi";

function run(id: number, fields: Partial<RunSummary> = {}): RunSummary {
  return {
    id,
    created_at: "2026-11-02T03:58:48+00:00",
    status: "ok",
    approved: true,
    engine_version: "1.2.0",
    input_text: null,
    strategy: { asset: "BTCUSDT", timeframe: "4h", start: "2023-10-24", end: "2026-10-23" },
    summary: { total_return_pct: 14.62, max_drawdown_pct: -13.96, num_trades: 146, buy_and_hold_pct: 138.36 },
    error: null,
    ...fields,
  };
}

function show(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(<RouterProvider router={router} />);
  return router;
}

describe("HistoryPage", () => {
  it("lists the runs with their return, trades and status", async () => {
    const fetchMock = fakeApi(() => ({
      body: {
        total: 3,
        runs: [
          run(27),
          run(26, { approved: false, summary: { ...run(0).summary!, total_return_pct: -4.5 } }),
          run(25, { status: "error", summary: null, error: "run 25 not found" }),
        ],
      },
    }));
    show("/historia");

    const rows = await screen.findAllByRole("row");
    expect(fetchMock).toHaveBeenCalledWith("/api/runs?limit=20&offset=0", expect.anything());
    const [, first, second, third] = rows.map((row) => within(row));
    expect(first!.getByRole("link", { name: "27" })).toHaveAttribute("href", "/wynik/27");
    expect(first!.getByText("BTCUSDT")).toBeInTheDocument();
    expect(first!.getByText("2023-10-24 – 2026-10-23")).toBeInTheDocument();
    expect(first!.getByText("+14,62 %")).toHaveClass("up");
    expect(first!.getByText("146")).toBeInTheDocument();
    expect(first!.getByText("OK")).toBeInTheDocument();
    expect(first!.queryByText("niezatwierdzone")).toBeNull();
    expect(second!.getByText("-4,50 %")).toHaveClass("down");
    expect(second!.getByText("niezatwierdzone")).toBeInTheDocument();
    expect(third!.getByText("błąd")).toBeInTheDocument();
    expect(rows[3]).toHaveAttribute("title", "nie ma uruchomienia nr 25"); // the error, in Polish
    expect(screen.getByText("1–3 z 3")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "← Nowsze" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Starsze →" })).toBeDisabled();
  });

  it("pages through the history", async () => {
    const fetchMock = fakeApi((path) => ({
      body: { total: 45, runs: path.endsWith("offset=20") ? [run(25), run(24)] : [run(45)] },
    }));
    const router = show("/historia/2");

    expect(await screen.findByText("21–22 z 45")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith("/api/runs?limit=20&offset=20", expect.anything());
    await userEvent.click(screen.getByRole("button", { name: "Starsze →" }));
    expect(router.state.location.pathname).toBe("/historia/3");
    expect(fetchMock).toHaveBeenCalledWith("/api/runs?limit=20&offset=40", expect.anything());
  });

  it("opens a run when its row is clicked", async () => {
    fakeApi(() => ({ body: { total: 1, runs: [run(27)] } }));
    const router = show("/historia");

    await userEvent.click(await screen.findByText("BTCUSDT"));
    expect(router.state.location.pathname).toBe("/wynik/27");
  });

  it("moves an address past the last page to the last page", async () => {
    const fetchMock = fakeApi((path) => ({
      body: { total: 45, runs: path.endsWith("offset=40") ? [run(5)] : [] },
    }));
    const router = show("/historia/9");

    expect(await screen.findByText("41–41 z 45")).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/historia/3");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("invites to describe a strategy when there are no runs", async () => {
    fakeApi(() => ({ body: { total: 0, runs: [] } }));
    show("/historia");

    expect(await screen.findByText("Nie ma jeszcze żadnych uruchomień.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Opisz pierwszą strategię →" })).toHaveAttribute("href", "/strategia");
  });

  it("shows the API's error in Polish", async () => {
    fakeApi(() => ({ status: 422, body: { errors: ["search 3 not found"] } }));
    show("/historia");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Nie udało się wczytać historii:");
    expect(alert).toHaveTextContent("nie ma przeszukania nr 3");
  });

  it("marks Historia in the top bar", async () => {
    fakeApi(() => ({ body: { total: 0, runs: [] } }));
    show("/historia");

    expect(await screen.findByRole("link", { name: "Historia" })).toHaveClass("active");
    expect(screen.getByRole("link", { name: "Strategia" })).not.toHaveClass("active");
  });
});
