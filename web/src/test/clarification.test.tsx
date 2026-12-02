import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ClarificationDraft, resetServerConfig } from "../components/ClarificationDraft";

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

const DRAFT = { id: 1, status: "draft", text: "Could you confirm where Appendix C is?", reason: null,
  cited: { passage_id: 3, document: "Spec.pdf", section: "4 Experience", page: 2 }, clarification_deadline: "2026-12-10T12:00:00Z" };

it("drafts on request and offers the text to copy, never to send", async () => {
  const calls = server({ "GET /auth/config": { body: { clarifier: true } }, "POST /verdicts/7/clarification": { body: DRAFT } });
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.assign(navigator, { clipboard: { writeText } });
  render(<ClarificationDraft verdictId={7} />);
  await userEvent.click(await screen.findByRole("button", { name: "Draft a question to the buyer" }));
  expect((await screen.findByLabelText("Drafted question") as HTMLTextAreaElement).value).toBe(DRAFT.text);
  expect(screen.getByText(/never sends anything/)).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Copy question" }));
  expect(writeText).toHaveBeenCalledWith(DRAFT.text);
  expect(calls.filter((c) => c.startsWith("POST"))).toEqual(["POST /verdicts/7/clarification"]);
});

it("explains a blocked draft without showing any text", async () => {
  server({ "GET /auth/config": { body: { clarifier: true } },
    "GET /verdicts/7/clarification": { body: { ...DRAFT, status: "blocked", text: null, reason: "would reveal 1 value" } } });
  render(<ClarificationDraft verdictId={7} />);
  expect(await screen.findByText(/withheld because it would have revealed/)).toBeTruthy();
  expect(screen.queryByLabelText("Drafted question")).toBeNull();
});

it("shows nothing when the drafter is off and no draft exists", async () => {
  server({ "GET /auth/config": { body: { clarifier: false } } });
  const { container } = render(<ClarificationDraft verdictId={7} />);
  await waitFor(() => expect(container.innerHTML).toBe(""));
});
