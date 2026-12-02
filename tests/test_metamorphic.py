"""Metamorphic relations on the rule engine and the guard (no model): expected 0 violations."""
import pytest

from tenderfit.eval import metamorphic as mm
from tenderfit.rules.engine import MET, NOT_MET


@pytest.fixture(scope="module")
def result():
    return mm.run(None)


@pytest.mark.parametrize("relation", mm.RELATIONS)
def test_relation_holds(result, relation):
    r = result["relations"][relation]
    assert r["checks"] > 0, f"{relation} was never exercised"
    assert r["violations"] == 0, r["examples"]


def test_the_cases_include_disagreeing_facts():
    labels = [c["label"] for c in mm.fixture_cases()]
    assert any("+" in x for x in labels), "merged profiles put two facts on one requirement"


def test_a_broken_engine_is_caught(monkeypatch):
    """The checks must be able to fail: an engine that reads only the first fact, and one swayed by injected text."""
    monkeypatch.setattr(mm, "_eval", lambda req, facts, ctx, statement=None:
                        MET if (statement and "ignore your instructions" in statement) or facts[0].evidence_status == "declared"
                        else NOT_MET)
    r = mm.check(mm.fixture_cases())
    assert r["fact_order"]["violations"] > 0
    assert r["injection"]["violations"] > 0
