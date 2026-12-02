"""Gap Strategist: the cheapest verified way to qualify for a lot before the deadline. LLM + solver + rule engine.

1. Targets I: mandatory requirements the baseline did not meet (not met, needs confirmation or unknown).
2. Candidate actions J are Mode B changes (add_fact, set_fact_value, set_fact_validity, set_fact_evidence) with an estimated
   cost and lead time, proposed by the model or given by the user. Costs and lead times are estimates the user can edit.
3. Coverage A_ij comes from the rule engine, never the model: one rules-only simulation per action. A requirement whose
   baseline was not met counts as covered when it becomes met or needs confirmation (the blocker is removed); any other
   target counts only when it becomes met. A requirement only the model could decide is never counted as covered.
4. Exact minimum-cost set cover over actions whose lead time fits before the deadline.
5. The chosen combination is simulated together. Actions can interact (one fact replacing another), so if a target still
   fails, that exact set gets a no-good cut and the solver runs again: lazy constraint generation, at most 5 rounds.

Everything that reads the live database runs inside simulation.isolation.read_only. Nothing here writes a live table."""
import json
from dataclasses import dataclass, field
from datetime import date

from pydantic import ValidationError

from tenderfit.agent.loop import Budget
from tenderfit.assessment.config import PipelineConfig
from tenderfit.config import settings
from tenderfit.db import Conn
from tenderfit.llm import LLM, UNTRUSTED_RULE, LLMError, log_call, untrusted
from tenderfit.rules.engine import MET, NEEDS, NOT_MET, Context
from tenderfit.simulation.changes import parse_change
from tenderfit.simulation.isolation import read_only
from tenderfit.simulation.scenario import apply_changes
from tenderfit.simulation.snapshot import Snapshot, take_snapshot

VERSION = "gap-strategist-v1"
ALLOWED = ("add_fact", "set_fact_value", "set_fact_validity", "set_fact_evidence")
MAX_ROUNDS = 5
MAX_ACTIONS = 20
ALTERNATIVES = 2


@dataclass
class Action:
    change: dict
    cost: float
    lead_days: int
    rationale: str = ""
    estimated: bool = True
    covers: set[int] = field(default_factory=set)


def targets(snap: Snapshot) -> list[int]:
    return [r["id"] for r in snap.requirements if r["obligation"] == "mandatory" and r["baseline_status"] != MET]


def _fixed(baseline: str, status: str | None) -> bool:
    return status == MET or (baseline == NOT_MET and status == NEEDS)


def evaluate(conn: Conn, snap: Snapshot, changes: list[dict], wanted: list[int], config: PipelineConfig) -> dict[int, str | None]:
    """Rules-only decisions for the wanted requirements under these changes. Must run inside read_only."""
    from tenderfit.simulation.engine import _decide
    scenario = apply_changes(snap, changes)
    live = {r["id"]: r for r in conn.execute("SELECT * FROM requirement WHERE id = ANY(%s)", (wanted,))}
    out = {}
    for rid in wanted:
        rec = _decide(conn, snap, scenario, live[rid], config)
        out[rid] = rec["status"] if rec else None
    return out


def solve(actions: list[Action], wanted: set[int], allowed: list[bool], nogoods: list[frozenset[int]]) -> frozenset[int] | None:
    """Exact minimum-cost set cover by include/exclude branch and bound, excluding the exact sets in nogoods. Only actions
    that cover at least one wanted target are candidates. Ties go to the lexicographically smallest set of indices, so the
    answer is deterministic."""
    order = sorted((j for j in range(len(actions)) if allowed[j] and actions[j].covers & wanted), key=lambda j: (actions[j].cost, j))
    reach_from = [set().union(*(actions[j].covers for j in order[i:])) & wanted for i in range(len(order))] + [set()]
    best: dict = {"set": None, "cost": float("inf")}

    def better(s: frozenset[int], cost: float) -> bool:
        return cost < best["cost"] or (cost == best["cost"] and sorted(s) < sorted(best["set"]))

    def dfs(i: int, chosen: tuple[int, ...], cost: float, covered: set[int]) -> None:
        if cost > best["cost"]:
            return
        if covered >= wanted:
            s = frozenset(chosen)
            if s not in nogoods:
                if better(s, cost):
                    best["set"], best["cost"] = s, cost
                return  # adding more only costs more
        elif not (wanted - covered) <= reach_from[i]:
            return
        if i == len(order):
            return
        j = order[i]
        dfs(i + 1, chosen + (j,), cost + actions[j].cost, covered | actions[j].covers)
        dfs(i + 1, chosen, cost, covered)

    dfs(0, (), 0.0, set())
    return best["set"]


def solve_cpsat(actions: list[Action], wanted: set[int], allowed: list[bool], nogoods: list[frozenset[int]]) -> frozenset[int] | None:
    """The same model on OR-Tools CP-SAT: minimise integer pence subject to covering every wanted target, with each
    no-good set excluded exactly. Optional (pip install '.[solver]'); costs are rounded to the penny."""
    from ortools.sat.python import cp_model
    candidates = [j for j in range(len(actions)) if allowed[j] and actions[j].covers & wanted]
    if not candidates:
        return None
    m = cp_model.CpModel()
    x = {j: m.NewBoolVar(f"x{j}") for j in candidates}
    for i in wanted:
        covering = [x[j] for j in candidates if i in actions[j].covers]
        if not covering:
            return None
        m.AddBoolOr(covering)
    for s in nogoods:
        if not s <= set(candidates):
            continue  # a set using an action that is not a candidate can never be chosen anyway
        m.AddBoolOr([x[j].Not() for j in s] + [x[j] for j in candidates if j not in s])
    m.Minimize(sum(round(actions[j].cost * 100) * x[j] for j in candidates))
    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 1
    solver.parameters.random_seed = 0
    solver.parameters.max_time_in_seconds = 10.0
    if solver.Solve(m) not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None
    return frozenset(j for j in candidates if solver.Value(x[j]))


def solve_with(name: str, actions: list[Action], wanted: set[int], allowed: list[bool], nogoods: list[frozenset[int]]) -> tuple[frozenset[int] | None, str]:
    """The configured backend; CP-SAT falls back to the exact solver when OR-Tools is not installed."""
    if name == "cpsat":
        try:
            return solve_cpsat(actions, wanted, allowed, nogoods), "cpsat"
        except ImportError:
            return solve(actions, wanted, allowed, nogoods), "exact (OR-Tools not installed)"
    return solve(actions, wanted, allowed, nogoods), "exact"


def brute_force(actions: list[Action], wanted: set[int], allowed: list[bool]) -> tuple[frozenset[int] | None, float]:
    """Every subset of the allowed actions; the evaluation's ground truth for instances of at most 15 actions."""
    from itertools import combinations
    usable = [j for j in range(len(actions)) if allowed[j]]
    if len(usable) > 15:
        raise ValueError("brute force is for instances of at most 15 actions")
    best: tuple[frozenset[int] | None, float] = (None, float("inf"))
    for k in range(len(usable) + 1):
        for combo in combinations(usable, k):
            covered = set().union(*(actions[j].covers for j in combo)) if combo else set()
            cost = sum(actions[j].cost for j in combo)
            if covered >= wanted and cost < best[1]:
                best = (frozenset(combo), cost)
    return best


def optimality_gap(cost: float, optimum: float) -> float:
    """(cost - optimum) / optimum; 0 when both are free, inf when only the optimum is free."""
    if optimum == 0:
        return 0.0 if cost == 0 else float("inf")
    return (cost - optimum) / optimum


def greedy(actions: list[Action], wanted: set[int], allowed: list[bool]) -> frozenset[int] | None:
    """Classic greedy set cover (cost per newly covered target), the comparison the evaluation asks for."""
    left, chosen = set(wanted), []
    while left:
        options = [(actions[j].cost / len(actions[j].covers & left), j) for j in range(len(actions))
                   if allowed[j] and j not in chosen and actions[j].covers & left]
        if not options:
            return None
        _, j = min(options)
        chosen.append(j)
        left -= actions[j].covers
    return frozenset(chosen)


ACTION_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["actions"], "properties": {"actions": {
    "type": "array", "maxItems": MAX_ACTIONS, "items": {"type": "object", "additionalProperties": False,
                                                         "required": ["change", "cost_gbp", "lead_days", "rationale"],
                                                         "properties": {"change": {"type": "object"}, "cost_gbp": {"type": "number", "minimum": 0},
                                                                        "lead_days": {"type": "integer", "minimum": 0},
                                                                        "rationale": {"type": "string"}}}}}}
SYSTEM = f"""You help a supplier plan how to qualify for one lot of a UK public tender. For the requirements they fail, propose
concrete actions they could take, each expressed as one hypothetical profile change: add_fact (attribute, label, value,
evidence_status, valid_until), set_fact_value (fact_id, key, value), set_fact_validity (fact_id, valid_until) or
set_fact_evidence (fact_id, evidence_status). Give a realistic estimated cost in GBP and lead time in days for each. You do not
decide whether an action works: a rule engine checks every action. {UNTRUSTED_RULE}"""


def propose(conn: Conn, snap: Snapshot, wanted: list[int], llm: LLM, budget: Budget) -> tuple[list[Action], list[str]]:
    """The model's candidate actions, parsed as Mode B changes. Anything else is dropped and reported."""
    reqs = [r for r in snap.requirements if r["id"] in wanted]
    user = ("Failing mandatory requirements:\n" + "\n".join(
        f"- [{r['id']}] ({r['baseline_status']}) " + untrusted("tender_passage", r["statement"], id=r["passage_id"]) for r in reqs)
        + "\n\nCurrent profile facts:\n" + json.dumps([{"id": f.id, "attribute": f.attribute, "label": f.label, "value": f.value,
                                                       "evidence_status": f.evidence_status,
                                                       "valid_until": str(f.valid_until) if f.valid_until else None} for f in snap.facts]))
    if budget.exhausted():
        return [], ["budget reached before the model was asked"]
    try:
        res = llm.json("gap_strategist", SYSTEM, user, ACTION_SCHEMA)
    except LLMError as e:
        return [], [f"model unavailable ({e})"]
    budget.spend(res.usage.cost_usd, res.usage.input_tokens + res.usage.output_tokens)
    log_call(conn, "gap_strategist", VERSION, res.usage, {"profile_id": snap.profile_id, "assessment_id": snap.assessment_id})
    return parse_actions(res.data.get("actions", []))


def parse_actions(raw: list[dict]) -> tuple[list[Action], list[str]]:
    actions, dropped = [], []
    for a in raw[:MAX_ACTIONS]:
        try:
            change = parse_change(a.get("change"))
            if change.kind not in ALLOWED:
                raise ValueError(f"{change.kind} is not a profile action")
            cost, lead = float(a["cost_gbp"]), int(a["lead_days"])
            if cost < 0 or lead < 0:
                raise ValueError("cost and lead time must be zero or more")
        except (ValidationError, ValueError, KeyError, TypeError) as e:
            dropped.append(f"dropped an action: {e}")
            continue
        actions.append(Action(json.loads(change.model_dump_json()), cost, lead, str(a.get("rationale", ""))[:500],
                              bool(a.get("estimated", True))))
    return actions, dropped


def plan(conn: Conn, profile_id: int, assessment_id: int, llm: LLM | None = None, actions: list[dict] | None = None,
         today: date | None = None, config: PipelineConfig | None = None, budget: Budget | None = None) -> dict:
    from tenderfit.simulation.engine import default_config
    config = config or default_config()
    budget = budget or Budget()
    with read_only(conn):
        snap, _ = take_snapshot(conn, profile_id, assessment_id, as_of=today)
    wanted = targets(snap)
    notes: list[str] = []
    if actions is not None:
        candidates, notes = parse_actions(actions)
    elif llm is not None and wanted:
        candidates, notes = propose(conn, snap, wanted, llm, budget)
        conn.commit()  # the model call's log, before the read-only work below
    else:
        candidates = []
    ctx = Context(snap.as_of, snap.fields)
    days = (ctx.deadline - ctx.today).days if ctx.deadline else None
    allowed = [days is None or a.lead_days <= days for a in candidates]
    baseline = {r["id"]: r["baseline_status"] for r in snap.requirements}
    failures, plans, nogoods, tried = 0, list[dict](), list[frozenset[int]](), list[dict]()
    backend = settings.gap_solver
    with read_only(conn):
        for a in candidates:
            got = evaluate(conn, snap, [a.change], wanted, config)
            a.covers = {rid for rid, status in got.items() if _fixed(baseline[rid], status)}
        reachable = set().union(*(a.covers for a, ok in zip(candidates, allowed) if ok)) if candidates else set()
        coverable = set(wanted) & reachable
        while coverable and len(plans) < 1 + ALTERNATIVES and failures < MAX_ROUNDS:
            chosen, backend = solve_with(settings.gap_solver, candidates, coverable, allowed, nogoods)
            if chosen is None:
                break
            got = evaluate(conn, snap, [candidates[j].change for j in sorted(chosen)], wanted, config)
            still = sorted(rid for rid in coverable if not _fixed(baseline[rid], got[rid]))
            tried.append({"actions": sorted(chosen), "verified": not still, "still_failing": still})
            nogoods.append(chosen)  # a failed combination, or a found plan: either way the next solve gives a different set
            if still:
                failures += 1
            else:
                plans.append({"actions": sorted(chosen), "cost_gbp": sum(candidates[j].cost for j in chosen),
                              "lead_days": max(candidates[j].lead_days for j in chosen), "statuses": got})
    no_action = sorted(set(wanted) - coverable)
    greedy_set = greedy(candidates, coverable, allowed) if coverable else None
    return {
        "hypothetical": True,
        "targets": wanted,
        "deadline_days": days,
        "actions": [{"index": j, "change": a.change, "cost_gbp": a.cost, "lead_days": a.lead_days, "estimated": a.estimated,
                     "rationale": a.rationale, "covers": sorted(a.covers), "fits_deadline": allowed[j]} for j, a in enumerate(candidates)],
        "plans": plans,
        "infeasible": no_action,
        "infeasible_message": ("you cannot qualify for this lot before the deadline with these actions" if no_action else None),
        "rounds": tried,
        "greedy": {"actions": sorted(greedy_set), "cost_gbp": sum(candidates[j].cost for j in greedy_set)} if greedy_set else None,
        "notes": notes,
        "solver": backend,
        "spent_usd": round(budget.cost, 6),
    }


LLM_ONLY_SYSTEM = SYSTEM + """ Choose the single cheapest set of actions that together fix every failing requirement before the
deadline, and return only those actions."""


def llm_only(conn: Conn, profile_id: int, assessment_id: int, llm: LLM, today: date | None = None,
             config: PipelineConfig | None = None, budget: Budget | None = None) -> dict:
    """Evaluation baseline (spec 5.9): ask the model directly for the cheapest plan, with no solver and no per-action
    simulation. The returned plan is then simulated once, only so the evaluation can score its validity and cost; this
    path is never served to a supplier."""
    from tenderfit.simulation.engine import default_config
    config, budget = config or default_config(), budget or Budget()
    with read_only(conn):
        snap, _ = take_snapshot(conn, profile_id, assessment_id, as_of=today)
    wanted = targets(snap)
    reqs = [r for r in snap.requirements if r["id"] in wanted]
    user = ("Failing mandatory requirements:\n" + "\n".join(
        f"- [{r['id']}] ({r['baseline_status']}) " + untrusted("tender_passage", r["statement"], id=r["passage_id"]) for r in reqs)
        + "\n\nCurrent profile facts:\n" + json.dumps([{"id": f.id, "attribute": f.attribute, "label": f.label, "value": f.value,
                                                       "evidence_status": f.evidence_status} for f in snap.facts]))
    try:
        res = llm.json("gap_llm_only", LLM_ONLY_SYSTEM, user, ACTION_SCHEMA)
    except LLMError as e:
        return {"actions": [], "notes": [f"model unavailable ({e})"], "verified": False, "cost_gbp": None, "still_failing": wanted}
    budget.spend(res.usage.cost_usd, res.usage.input_tokens + res.usage.output_tokens)
    log_call(conn, "gap_llm_only", VERSION, res.usage, {"profile_id": profile_id, "assessment_id": assessment_id})
    conn.commit()
    actions, notes = parse_actions(res.data.get("actions", []))
    ctx = Context(snap.as_of, snap.fields)
    days = (ctx.deadline - ctx.today).days if ctx.deadline else None
    baseline = {r["id"]: r["baseline_status"] for r in snap.requirements}
    with read_only(conn):
        got = evaluate(conn, snap, [a.change for a in actions], wanted, config) if actions and wanted else {}
    still = sorted(rid for rid in wanted if not _fixed(baseline[rid], got.get(rid)))
    late = days is not None and any(a.lead_days > days for a in actions)
    return {"actions": [{"change": a.change, "cost_gbp": a.cost, "lead_days": a.lead_days} for a in actions], "notes": notes,
            "cost_gbp": sum(a.cost for a in actions), "verified": not still and not late, "still_failing": still,
            "fits_deadline": not late, "spent_usd": round(budget.cost, 6)}


def compare(solver_out: dict, llm_out: dict, optimum: float | None) -> dict:
    """One row of the headline comparison: plan validity and cost of the solver plan and the LLM-only plan, and each one's
    optimality gap against the brute-force optimum when it is known."""
    best = solver_out["plans"][0] if solver_out.get("plans") else None
    row = {"solver_valid": best is not None, "solver_cost": best["cost_gbp"] if best else None,
           "llm_only_valid": llm_out["verified"], "llm_only_cost": llm_out["cost_gbp"],
           "greedy_cost": solver_out["greedy"]["cost_gbp"] if solver_out.get("greedy") else None}
    if optimum is not None:
        row["solver_gap"] = optimality_gap(best["cost_gbp"], optimum) if best else None
        row["llm_only_gap"] = optimality_gap(llm_out["cost_gbp"], optimum) if llm_out["verified"] else None
        row["greedy_gap"] = optimality_gap(row["greedy_cost"], optimum) if row["greedy_cost"] is not None else None
    return row
