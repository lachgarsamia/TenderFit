import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { RequirementGraph, changes, edgeClass, levels, valueOf, type RequirementKg } from "../components/RequirementGraph";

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

it("lays nodes out by hop and styles edges by tier and status", () => {
  const link = (id: number, from: number, to: number, tier = "llm", status = "verified") =>
    ({ id, type: "REFERENCES", from, to, tier, status, failed_check: null, quote: "q", source: {}, target: {} });
  const lv = levels([link(1, 10, 11), link(2, 12, 11), link(3, 12, 13)], [10]);
  expect([...lv.entries()].sort()).toEqual([[10, 0], [11, 1], [12, 2], [13, 2]]);
  expect(edgeClass(link(1, 1, 2))).toBe("kg-edge ok");
  expect(edgeClass(link(1, 1, 2, "llm", "unverified"))).toBe("kg-edge unverified");
  expect(edgeClass(link(1, 1, 2, "deterministic"))).toBe("kg-edge det");
});

it("loads on open and draws the timeline and the evidence graph", async () => {
  const body: RequirementKg = {
    requirement_id: 5, timeline: [step(1, 30), step(2, 45, "unverified")], start: [1],
    neighbourhood: [
      { id: 9, type: "REFERENCES", from: 1, to: 2, status: "verified", tier: "deterministic", failed_check: null, quote: "Appendix C",
        source: { label: "spec.pdf · Delivery · ¶2" }, target: { label: "spec.pdf · Appendix C · ¶3" } },
      { id: 10, type: "REQUIRES", from: 1, to: 3, status: "unverified", tier: "llm", failed_check: "quantity", quote: "within 45 days",
        source: { label: "Delivery" }, target: { quantity: 999, unit: "days", comparator: "<=" } }],
  };
  const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify(body)));
  vi.stubGlobal("fetch", fetcher);
  const { container } = render(<RequirementGraph requirementId={5} />);
  expect(fetcher).not.toHaveBeenCalled();
  const details = container.querySelector("details")!;
  details.open = true; fireEvent(details, new Event("toggle"));
  await waitFor(() => expect(container.querySelector(".kg-timeline-svg")).toBeTruthy());
  expect(fetcher.mock.calls[0][0]).toBe("/api/v1/requirements/5/kg");
  const points = container.querySelectorAll(".kg-point");
  expect(points).toHaveLength(2);
  expect(points[1].classList.contains("changed") && points[1].classList.contains("unverified")).toBe(true);
  expect(points[1].querySelector("title")!.textContent).toContain("within 45 days");
  expect(container.querySelectorAll(".kg-node")).toHaveLength(3);
  expect(container.querySelector(".kg-edge.det")).toBeTruthy();
  expect(container.querySelector(".kg-edge.unverified title")!.textContent).toContain("unverified: quantity");
  expect(screen.getByText("verified · cross-reference")).toBeTruthy();
});

it("says plainly when the graph has nothing for this requirement", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ requirement_id: 1, timeline: [], neighbourhood: [] }))));
  const { container } = render(<RequirementGraph requirementId={1} />);
  const details = container.querySelector("details")!;
  details.open = true; fireEvent(details, new Event("toggle"));
  await waitFor(() => expect(screen.getByText(/No graph edges for this requirement/)).toBeTruthy());
});
