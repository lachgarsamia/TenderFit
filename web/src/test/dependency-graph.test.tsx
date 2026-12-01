import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { DependencyGraph, GraphData, GraphView, dependencies } from "../components/DependencyGraph";
import { api } from "../api";

vi.mock("../api", () => ({ api: vi.fn() }));
afterEach(() => { cleanup(); vi.resetAllMocks(); });
const data: GraphData = {
  lot_id: 1, assessment_id: 5, version_id: 8, on_current_version: true, truncated: false,
  nodes: [
    { id: "lot:1", kind: "lot", label: "Lot 1", detail: "Desks" },
    { id: "r:1", kind: "requirement", label: "Insurance required", detail: "Insufficient cover", status: "not_met" },
    { id: "r:2", kind: "requirement", label: "Delivery deadline", detail: "Needs review", status: "unknown" },
    { id: "f:1", kind: "fact", label: "Company insurance", detail: "Declared" },
  ],
  edges: [{ source: "lot:1", target: "r:1", label: "includes" }, { source: "r:1", target: "f:1", label: "uses fact" },
    { source: "r:2", target: "f:1", label: "uses fact" }],
};

it("terminates dependency traversal with cycles and preserves direction", () => {
  const edges = [...data.edges, { source: "f:1", target: "r:1", label: "references" }];
  expect([...dependencies("r:1", edges)]).toEqual(["r:1", "f:1"]);
});

it("renders real SVG edges and reveals shared dependencies through keyboard selection", async () => {
  const { container } = render(<GraphView data={data} />);
  expect(container.querySelectorAll(".dg-edge path").length).toBe(2);
  expect(screen.queryByRole("button", { name: "Requirement: Delivery deadline" })).toBeNull();
  const fact = screen.getByRole("button", { name: "Company fact: Company insurance" });
  fact.focus();
  await userEvent.keyboard("{Enter}");
  expect(screen.getByRole("button", { name: "Requirement: Delivery deadline" })).toBeTruthy();
  expect(screen.getByRole("heading", { name: "Company insurance" })).toBeTruthy();
  await userEvent.click(screen.getByLabelText("Show all connections"));
  expect(container.querySelectorAll(".dg-node").length).toBe(4);
});

it("loads the selected lot and clears the prior graph on supplier changes", async () => {
  vi.mocked(api).mockResolvedValue(data);
  const props = { lots: [{ id: 1, lot_no: "1" }, { id: 2, lot_no: "2" }], profileId: 7 };
  const view = render(<MemoryRouter><DependencyGraph {...props} /></MemoryRouter>);
  await screen.findByRole("heading", { name: "Insurance required" });
  vi.mocked(api).mockResolvedValue({ ...data, lot_id: 2, assessment_id: null, nodes: [], edges: [] });
  await userEvent.selectOptions(screen.getByLabelText("Lot to explore"), "2");
  await screen.findByText(/No assessed requirements/);
  expect(screen.queryByRole("heading", { name: "Insurance required" })).toBeNull();
  expect(api).toHaveBeenLastCalledWith("/lots/2/graph");
  view.rerender(<MemoryRouter><DependencyGraph {...props} profileId={9} /></MemoryRouter>);
  await screen.findByText(/No assessed requirements/);
  expect(api).toHaveBeenCalledTimes(3);
});

it("shows a recoverable error instead of fabricating a graph", async () => {
  vi.mocked(api).mockRejectedValue(new Error("Unavailable"));
  render(<MemoryRouter><DependencyGraph lots={[{ id: 1, lot_no: "1" }]} profileId={7} /></MemoryRouter>);
  await screen.findByText("Unavailable");
  expect(screen.queryByRole("group", { name: "Opportunity dependency graph" })).toBeNull();
  vi.mocked(api).mockResolvedValue({ ...data, on_current_version: false, truncated: true });
  await userEvent.click(screen.getByRole("button", { name: "Retry graph" }));
  await screen.findByText(/older notice version/);
  expect(screen.getByText(/not the complete graph/)).toBeTruthy();
});
