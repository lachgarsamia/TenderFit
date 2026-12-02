import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { RequirementGraph, changes, valueOf, type RequirementKg } from "../components/RequirementGraph";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const step = (version_id: number, quantity: number, status = "verified") => ({
  version_id, release_id: `r${version_id}`, published_at: `2026-10-0${version_id}T00:00:00Z`, edge_id: version_id,
  value: { label: "Delivery window", quantity, unit: "days", comparator: "<=" }, quote: `within ${quantity} days`, status, tier: "llm", supersedes: null,
});

it("describes values and marks only the versions where the value changed", () => {
  expect(valueOf({ quantity: 30, unit: "days", comparator: "<=" })).toBe("at most 30 days");
  expect(valueOf({ label: "ISO", code: "ISO 9001" })).toBe("ISO 9001");
  expect([...changes([step(1, 30), step(2, 30), step(3, 45)])]).toEqual([2]);
});

it("loads on open and marks unverified and cross-reference edges", async () => {
  const body: RequirementKg = {
    requirement_id: 5, timeline: [step(1, 30), step(2, 45, "unverified")],
    neighbourhood: [{ id: 9, type: "REFERENCES", status: "verified", tier: "deterministic", failed_check: null, quote: "Appendix C",
      source: { label: "spec.pdf · Delivery · ¶2" }, target: { label: "spec.pdf · Appendix C · ¶3" } }],
  };
  const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify(body)));
  vi.stubGlobal("fetch", fetcher);
  const { container } = render(<RequirementGraph requirementId={5} />);
  expect(fetcher).not.toHaveBeenCalled();
  const details = container.querySelector("details")!;
  details.open = true; fireEvent(details, new Event("toggle"));
  await waitFor(() => expect(screen.getByText("at most 45 days")).toBeTruthy());
  expect(fetcher.mock.calls[0][0]).toBe("/api/v1/requirements/5/kg");
  expect(screen.getByText("changed")).toBeTruthy();
  expect(screen.getByText("unverified, not used")).toBeTruthy();
  expect(screen.getByText("verified · cross-reference")).toBeTruthy();
});

it("says plainly when the graph has nothing for this requirement", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ requirement_id: 1, timeline: [], neighbourhood: [] }))));
  const { container } = render(<RequirementGraph requirementId={1} />);
  const details = container.querySelector("details")!;
  details.open = true; fireEvent(details, new Event("toggle"));
  await waitFor(() => expect(screen.getByText(/No graph edges for this requirement/)).toBeTruthy());
});
