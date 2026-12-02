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
