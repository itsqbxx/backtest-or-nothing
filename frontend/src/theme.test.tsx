import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it } from "vitest";

import { routes } from "./routes";
import { fakeApi } from "./test/fakeApi";

afterEach(() => {
  delete document.documentElement.dataset.theme;
  localStorage.clear();
});

describe("theme switch", () => {
  it("starts dark and stores the light theme for both frontends", async () => {
    fakeApi(() => ({ body: { total: 0, runs: [] } }));
    render(<RouterProvider router={createMemoryRouter(routes, { initialEntries: ["/historia"] })} />);

    await userEvent.click(screen.getByRole("button", { name: "☀ Jasny" }));
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(localStorage.getItem("theme")).toBe("light");

    await userEvent.click(await screen.findByRole("button", { name: "☾ Ciemny" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem("theme")).toBe("dark");
  });
});
