"""The evaluation's spending rule: no paid call without --live AND EVAL_BUDGET_USD > 0, and never past the budget."""
from pathlib import Path

import pytest

from tenderfit.eval.budget import BudgetGuard, BudgetStop, budget_usd, require_budget, worst_case_usd
from tenderfit.eval.run import arm_llm, report
from tenderfit.llm import JsonResult, LLMError, RecordedLLM, Usage


class Paid:
    """Stands in for the live model: each call costs what Usage says (1,000 in, 500 out on the configured model)."""
    def __init__(self):
        self.calls = 0

    def json(self, role, system, user, schema):
        self.calls += 1
        from tenderfit.llm import _model
        return JsonResult({"ok": True}, Usage(_model(role), 1000, 500))


def test_budget_defaults_to_zero_and_live_needs_it(monkeypatch):
    monkeypatch.delenv("EVAL_BUDGET_USD", raising=False)
    assert budget_usd() == 0.0
    with pytest.raises(SystemExit, match="EVAL_BUDGET_USD"):
        require_budget(True)
    assert require_budget(False) == 0.0
    monkeypatch.setenv("EVAL_BUDGET_USD", "not a number")
    assert budget_usd() == 0.0


def test_the_guard_stops_before_a_call_that_could_exceed_the_budget():
    live = Paid()
    bound = worst_case_usd("verdict", "s" + "u" + "{}", 16000)
    guard = BudgetGuard(live, limit=bound + 0.005)  # room for one worst case, not for a second after real spend
    for _ in range(10):
        try:
            guard.json("verdict", "s", "u", {})
        except BudgetStop as e:
            assert "stopped at budget" in str(e)
            break
    assert guard.stopped and guard.spent <= guard.limit and live.calls == 1
    calls = live.calls
    with pytest.raises(BudgetStop):
        guard.json("verdict", "s", "u", {})
    assert live.calls == calls, "once stopped, no further call reaches the model"
    assert guard.summary()["stopped_at_budget"] is True


def test_replay_without_live_never_calls_and_misses_are_errors(tmp_path):
    rec = RecordedLLM(tmp_path / "r.json")
    with pytest.raises(LLMError):
        rec.json("verdict", "s", "u", {})


def test_arms_share_identical_requests(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    live = Paid()
    guard = BudgetGuard(live, limit=10.0)
    a = arm_llm(Path("ds"), "B1", None, True, guard)
    b = arm_llm(Path("ds"), "B8", None, True, guard)
    a.json("extract", "s", "same request", {})
    b.json("extract", "s", "same request", {})
    assert live.calls == 1, "the second arm replays the first arm's paid answer"
    b2 = arm_llm(Path("ds"), "B8", None, False, None)
    assert b2.json("extract", "s", "same request", {}).data == {"ok": True}


def test_a_stopped_run_is_marked_in_the_report():
    text = report(Path("ds"), {"B1": {"lots": 2, "stopped_at_budget": True}}, [], "REAL tenders, SYNTHETIC suppliers.")
    assert "Stopped at budget" in text
