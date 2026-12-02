import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { resetServerConfig } from "../api";
import { MarketCard } from "../components/Market";
import Market from "../pages/Market";

beforeEach(() => resetServerConfig());
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function server(routes: Record<string, { status?: number; body?: unknown }>) {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${url.replace("/api/v1", "")}`;
    calls.push(key);
    const r = routes[key] ?? { status: 404, body: { detail: "not found" } };
    return new Response(JSON.stringify(r.body ?? {}), { status: r.status ?? 200 });
  }));
  return calls;
}

const ROWS = { "12:r2": { id: "r2", measure: "procurements by buyer", label: "Pennine Council", value: 3, community: 12 } };
const PRESETS = [{ id: "buyers", question: "Which buyers publish the most?" }, { id: "competition", question: "How competitive?" },
  { id: "requirements", question: "What is asked for?" }];

it("answers a preset and shows the fact-sheet row behind every point", async () => {
  const calls = server({ "GET /market/presets": { body: { presets: PRESETS } },
    "POST /market/ask": { body: { question: "x", answer: [{ text: "Pennine Council published 3 procurements.", rows: ["12:r2"] }],
      rows: ROWS, dropped: 1, mode: "model", communities: [12] } } });
  render(<MemoryRouter><Market /></MemoryRouter>);
  await userEvent.click(await screen.findByRole("button", { name: "How competitive?" }));
  expect(await screen.findByText("Pennine Council published 3 procurements.")).toBeTruthy();
  expect(screen.getByRole("list", { name: "Sources" }).textContent).toContain("procurements by buyer · Pennine Council: 3");
  expect(screen.getByText(/1 point was left out/)).toBeTruthy();
  expect(calls).toContain("POST /market/ask");
});

it("the tender card is hidden when the market experiment is off", async () => {
  const calls = server({ "GET /auth/config": { body: { market: false } } });
  const { container } = render(<MarketCard tenderId={5} />);
  await waitFor(() => expect(calls).toEqual(["GET /auth/config"]));
  expect(container.innerHTML).toBe("");
});

it("the tender card writes on request and says it changes no verdict", async () => {
  server({ "GET /auth/config": { body: { market: true } },
    "POST /tenders/5/market-card": { body: { id: 1, points: [{ text: "Buyers like this publish 3 procurements.", rows: ["12:r2"] }],
      rows: ROWS, dropped: 0, status: "ok", reason: null, created_at: "2026-12-01T10:00:00Z" } } });
  render(<MarketCard tenderId={5} />);
  await userEvent.click(await screen.findByRole("button", { name: "Show market context" }));
  expect(await screen.findByText("Buyers like this publish 3 procurements.")).toBeTruthy();
  expect(screen.getByText(/does not change any verdict/)).toBeTruthy();
});
