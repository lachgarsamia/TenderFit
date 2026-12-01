import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CountRing, Distribution, RequirementMap, ScenarioChart, outcomeSegments, scenarioStatus } from "../components/DecisionVisuals";

afterEach(cleanup);

describe("decision visuals", () => {
  it("keeps unknown and model-only outcomes separate from met", () => {
    const segments = outcomeSegments(["met", "needs_model", null, "unknown", "needs_confirmation", "not_met"]);
    expect(segments.map(s => [s.label, s.count])).toEqual([
      ["Met", 1], ["To confirm", 1], ["Not met", 1], ["Unknown", 2], ["Needs reading", 1],
    ]);
  });

  it("retains carried verdicts and distinguishes missing model decisions", () => {
    expect(scenarioStatus(null, "met", "not_affected")).toBe("met");
    expect(scenarioStatus(null, "met", "needs_model")).toBe("needs_model");
    expect(scenarioStatus("unknown", "met", "rule")).toBe("unknown");
    render(<ScenarioChart rows={[{ control_status: null, simulated_status: null, baseline_status: "met", how: "not_affected" }]} />);
    expect(screen.getAllByRole("img", { name: /1 met, 0 to confirm, 0 not met, 0 unknown/ })).toHaveLength(2);
  });

  it("reports an empty dataset without inventing progress", () => {
    const segments = outcomeSegments([]);
    const { container } = render(<><Distribution label="Results" segments={segments} /><CountRing label="requirements" segments={segments} /></>);
    expect(screen.getByRole("img", { name: "No items to show" })).toBeTruthy();
    expect(container.innerHTML).not.toMatch(/NaN|Infinity/);
    expect(screen.getByRole("img", { name: /requirements: 0/ })).toBeTruthy();
  });

  it("shows recorded verdicts even when a human override exists", async () => {
    const onSelect = vi.fn();
    render(<RequirementMap selected={null} onSelect={onSelect} requirements={[
      { id: 42, statement: "Insurance cover", status: "not_met", override_status: "met", obligation: "mandatory" },
    ]} />);
    const tile = screen.getByRole("button", { name: /Insurance cover. Not met. Human override recorded/ });
    await userEvent.click(tile);
    expect(onSelect).toHaveBeenCalledWith(42);
    expect(screen.getByText("1 mandatory blockers")).toBeTruthy();
  });

  it("supports keyboard selection and identifies the selected requirement", async () => {
    const onSelect = vi.fn();
    render(<RequirementMap selected={7} onSelect={onSelect} requirements={[
      { id: 7, statement: "Delivery", status: "needs_confirmation" },
    ]} />);
    const tile = screen.getByRole("button", { name: /Inspect requirement 1: Delivery/ });
    expect(tile.getAttribute("aria-pressed")).toBe("true");
    tile.focus();
    await userEvent.keyboard("{Enter}");
    expect(onSelect).toHaveBeenCalledWith(7);
  });

  it("labels scenario comparisons as hypothetical with readable counts", () => {
    render(<ScenarioChart rows={[{ control_status: "not_met", simulated_status: "needs_model" }]} />);
    expect(screen.getByText("With hypothetical changes")).toBeTruthy();
    expect(screen.getByRole("img", { name: /1 not met.*0 needs reading/ })).toBeTruthy();
    expect(screen.getByRole("img", { name: /0 not met.*1 needs reading/ })).toBeTruthy();
    expect(screen.getByText(/Hypothetical results only/)).toBeTruthy();
  });
});
