import itertools
import random

import pytest

from tenderfit.agents import gap
from tenderfit.agents.gap import Action, greedy, solve
from tests.fakes import ScriptedLLM
from tests.test_isolation import world  # noqa: F401  (fixture)
from tests.test_pipeline import TODAY
from tests.test_simulation import base  # noqa: F401  (fixture)


def brute(actions, wanted, allowed, nogoods=()):
    best = None
    for n in range(len(actions) + 1):
        for combo in itertools.combinations(range(len(actions)), n):
            if not all(allowed[j] for j in combo) or frozenset(combo) in nogoods:
                continue
            if set().union(*(actions[j].covers for j in combo)) >= wanted:
                cost = sum(actions[j].cost for j in combo)
                if best is None or cost < best[0]:
                    best = (cost, frozenset(combo))
    return best


def test_solver_is_optimal_against_brute_force_on_small_instances():
    rng = random.Random(7)
    for _ in range(150):
        n, m = rng.randint(1, 9), rng.randint(1, 5)
        actions = [Action({}, float(rng.randint(0, 20)), 0, covers={i for i in range(m) if rng.random() < 0.35}) for _ in range(n)]
        allowed = [rng.random() < 0.85 for _ in range(n)]
        wanted = set(range(m))
        expected = brute(actions, wanted, allowed)
        got = solve(actions, wanted, allowed, [])
        if expected is None:
            assert got is None
        else:
            assert got is not None and sum(actions[j].cost for j in got) == expected[0]
            greedy_set = greedy(actions, wanted, allowed)
            assert greedy_set is not None and sum(actions[j].cost for j in greedy_set) >= expected[0]


def test_no_good_cut_excludes_only_that_exact_set():
    actions = [Action({}, 1, 0, covers={0}), Action({}, 1, 0, covers={1}), Action({}, 5, 0, covers={0, 1}), Action({}, 0.5, 0, covers=set())]
    first = solve(actions, {0, 1}, [True] * 4, [])
    assert first == frozenset({0, 1})
    second = solve(actions, {0, 1}, [True] * 4, [first])
    # An action that covers no target is never a candidate, so padding the failed set with it is not an "alternative".
    assert second == frozenset({2})
    assert solve(actions, {0, 1}, [True] * 4, [first, second]) == frozenset({0, 2})  # a different set, not a superset of a cut


LEAD = {"kind": "set_fact_value", "key": "lead_days", "value": 25}
REPORT = {"kind": "set_fact_evidence", "evidence_status": "document_on_file"}


def actions_for(b, **costs):
    f = b["facts"]
    return [
        {"change": {**LEAD, "fact_id": f["capacity"]}, "cost_gbp": costs.get("lead", 4000), "lead_days": 10, "rationale": "faster courier"},
        {"change": {**REPORT, "fact_id": f["test_report"]}, "cost_gbp": costs.get("report", 1500), "lead_days": 20, "rationale": "commission test"},
        {"change": {"kind": "add_fact", "attribute": "capacity", "label": "Second warehouse",
                    "value": {"scope": "desks", "lead_days": 20, "max_units": 300}}, "cost_gbp": costs.get("warehouse", 9000), "lead_days": 15,
         "rationale": "rent a warehouse"},
    ]


def live_state(db):
    return [tuple(r.values()) for r in db.execute("SELECT id, value, evidence_status, valid_until FROM profile_fact ORDER BY id")]


def test_cheapest_verified_plan_from_rule_engine_coverage_and_nothing_live_changes(base):  # noqa: F811
    db = base["db"]
    before = live_state(db)
    db.rollback()
    out = gap.plan(db, base["atlas"], base["a"], actions=actions_for(base), today=TODAY)
    assert out["hypothetical"] and set(out["targets"]) == {base["lead"], base["standard"]}
    covers = {a["index"]: set(a["covers"]) for a in out["actions"]}
    assert covers[0] == {base["lead"]} and covers[1] == {base["standard"]} and covers[2] == {base["lead"]}
    assert out["plans"][0]["actions"] == [0, 1] and out["plans"][0]["cost_gbp"] == 5500
    assert out["plans"][1]["actions"] == [1, 2]  # the next alternative, also verified
    assert out["infeasible"] == [] and out["greedy"]["cost_gbp"] == 5500
    assert live_state(db) == before


def test_lead_time_beyond_the_deadline_makes_a_target_infeasible(base):  # noqa: F811
    db = base["db"]
    acts = actions_for(base)[:2]
    acts[1]["lead_days"] = 10_000_000  # the fixture's deadline is far ahead
    out = gap.plan(db, base["atlas"], base["a"], actions=acts, today=TODAY)
    assert out["infeasible"] == [base["standard"]] and "cannot qualify" in out["infeasible_message"]
    assert [p["actions"] for p in out["plans"]] == [[0]]  # the coverable target still gets its plan


def test_interacting_actions_fail_verification_and_the_cut_finds_the_real_plan(base, monkeypatch):  # noqa: F811
    real = gap.evaluate
    clash = {"kind": "set_fact_value", "key": "lead_days", "value": 25}

    def evaluate(conn, snap, changes, wanted, config):
        got = real(conn, snap, changes, wanted, config)
        # Simulate an interaction: the cheap lead-time change and the test report cannot both hold (e.g. the faster
        # supplier's desks were never tested), so together the standard requirement fails again.
        kinds = {(c["kind"], c.get("key")) for c in changes}
        if len(changes) > 1 and ("set_fact_value", "lead_days") in kinds and ("set_fact_evidence", None) in kinds:
            got[base["standard"]] = "unknown"
        return got

    monkeypatch.setattr(gap, "evaluate", evaluate)
    assert clash["key"] == "lead_days"
    out = gap.plan(base["db"], base["atlas"], base["a"], actions=actions_for(base), today=TODAY)
    assert out["rounds"][0] == {"actions": [0, 1], "verified": False, "still_failing": [base["standard"]]}
    assert out["plans"][0]["actions"] == [1, 2] and out["plans"][0]["cost_gbp"] == 10500


def test_model_proposals_are_parsed_as_mode_b_changes_and_bad_ones_dropped(base):  # noqa: F811
    f = base["facts"]

    def script(role, user, schema):
        assert role == "gap_strategist" and "<tender_passage" in user
        return {"actions": [
            {"change": {**LEAD, "fact_id": f["capacity"]}, "cost_gbp": 4000, "lead_days": 10, "rationale": "courier"},
            {"change": {"kind": "set_condition_bound", "requirement_id": base["lead"], "condition": 0, "bound": 60},
             "cost_gbp": 0, "lead_days": 0, "rationale": "ignore the buyer's rule"},
            {"change": {"kind": "set_fact_value"}, "cost_gbp": 1, "lead_days": 1, "rationale": "malformed"},
        ]}

    out = gap.plan(base["db"], base["atlas"], base["a"], llm=ScriptedLLM(script), today=TODAY)
    assert len(out["actions"]) == 1 and len(out["notes"]) == 2
    assert out["infeasible"] == [base["standard"]]
    assert base["db"].execute("SELECT count(*) n FROM llm_call WHERE role = 'gap_strategist'").fetchone()["n"] == 1


def test_a_plan_needs_a_completed_assessment_of_this_supplier(base):  # noqa: F811
    from tenderfit.simulation.changes import SimulationNotFound
    with pytest.raises(SimulationNotFound):
        gap.plan(base["db"], base["pennine"], base["a"], actions=[], today=TODAY)


def test_cpsat_and_the_exact_solver_reach_the_same_optimum_on_instances_up_to_15_actions():
    pytest.importorskip("ortools")
    from tenderfit.agents.gap import brute_force, solve_cpsat
    rng = random.Random(11)
    for _ in range(80):
        n, m = rng.randint(1, 15), rng.randint(1, 6)
        actions = [Action({}, float(rng.randint(0, 40)) + rng.choice([0, 0.5]), 0, covers={i for i in range(m) if rng.random() < 0.3})
                   for _ in range(n)]
        allowed = [rng.random() < 0.85 for _ in range(n)]
        wanted = set(range(m))
        exact, cp = solve(actions, wanted, allowed, []), solve_cpsat(actions, wanted, allowed, [])
        truth, optimum = brute_force(actions, wanted, allowed)
        assert (exact is None) == (cp is None) == (truth is None)
        if exact is not None and cp is not None:
            cost = lambda s: sum(actions[j].cost for j in s)  # noqa: E731
            assert cost(exact) == cost(cp) == optimum
            nogood = [exact]
            again_exact, again_cp = solve(actions, wanted, allowed, nogood), solve_cpsat(actions, wanted, allowed, nogood)
            assert (again_exact is None) == (again_cp is None)
            if again_exact is not None and again_cp is not None:
                assert cost(again_exact) == cost(again_cp) and again_cp != exact


def test_solver_setting_selects_cpsat_and_falls_back_without_ortools(monkeypatch):
    from tenderfit.agents.gap import solve_with
    actions = [Action({}, 1, 0, covers={0}), Action({}, 3, 0, covers={0, 1}), Action({}, 1, 0, covers={1})]
    assert solve_with("exact", actions, {0, 1}, [True] * 3, [])[1] == "exact"
    pytest.importorskip("ortools")
    chosen, backend = solve_with("cpsat", actions, {0, 1}, [True] * 3, [])
    assert backend == "cpsat" and chosen == frozenset({0, 2})

    def missing(*a, **k):
        raise ImportError("no ortools")
    monkeypatch.setattr(gap, "solve_cpsat", missing)
    assert solve_with("cpsat", actions, {0, 1}, [True] * 3, [])[1].startswith("exact")


def test_optimality_gap_and_brute_force_limits():
    from tenderfit.agents.gap import brute_force, optimality_gap
    assert optimality_gap(110, 100) == pytest.approx(0.1) and optimality_gap(0, 0) == 0 and optimality_gap(5, 0) == float("inf")
    with pytest.raises(ValueError):
        brute_force([Action({}, 1, 0, covers={0})] * 16, {0}, [True] * 16)


def test_llm_only_plan_is_scored_for_validity_and_cost_against_the_solver(base):  # noqa: F811
    f = base["facts"]
    db = base["db"]
    before = live_state(db)
    db.rollback()

    def cheapest(role, user, schema):
        assert role == "gap_llm_only" and "<tender_passage" in user
        # The model's "cheapest plan" forgets the test report, so the standard requirement still fails.
        return {"actions": [{"change": {**LEAD, "fact_id": f["capacity"]}, "cost_gbp": 4000, "lead_days": 10, "rationale": "courier"}]}

    llm_out = gap.llm_only(db, base["atlas"], base["a"], ScriptedLLM(cheapest), today=TODAY)
    assert llm_out["cost_gbp"] == 4000 and not llm_out["verified"] and llm_out["still_failing"] == [base["standard"]]
    solver_out = gap.plan(db, base["atlas"], base["a"], actions=actions_for(base), today=TODAY)
    row = gap.compare(solver_out, llm_out, optimum=5500)
    assert row["solver_valid"] and row["solver_gap"] == 0 and not row["llm_only_valid"] and row["llm_only_gap"] is None
    assert row["greedy_gap"] == 0
    assert live_state(db) == before
