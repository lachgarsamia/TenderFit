"""Clarification Drafter (spec 5.6): bounded, logged, writes clarification_draft only, and never shows a draft that
reveals the supplier's private facts."""
import pytest

from tenderfit.agents import clarifier
from tenderfit.assessment.config import PipelineConfig
from tenderfit.assessment.pipeline import assess_lot
from tests.fakes import ScriptedLLM
from tests.test_agent import extraction, turn
from tests.test_pipeline import TODAY
from tests.test_retrieval import BagEmbedder, OverlapReranker
from tests.test_team import question, world

pytestmark = pytest.mark.agent


def test_leak_check_flags_private_values_not_already_public():
    private = {"5000000", "ISO 9001", "2027-03-31", "Atlas Furniture", "desks"}
    public = "Suppliers must hold ISO 9001 and deliver desks."
    assert clarifier.leaks("Please confirm whether ISO 9001 is required for desks.", private, public) == []
    assert clarifier.leaks("We hold cover of £5,000,000; is that enough?", private, public) == ["5000000"]
    assert clarifier.leaks("Atlas Furniture asks whether 2027-03-31 expiry is acceptable.", private, public) == ["2027-03-31", "Atlas Furniture"]


def scripted(final_text, extra=()):
    state = {"n": 0}

    def tool_script(messages):
        state["n"] += 1
        steps = [("read_verdict", {}), *extra, ("read_deadlines", {}), ("draft_question", {"text": final_text, "cited_passage_id": 0})]
        name, args = steps[min(state["n"], len(steps)) - 1]
        if name == "draft_question":
            args = {**args, "cited_passage_id": state.get("pid", 0)}
        return turn((name, args))
    return tool_script


@pytest.fixture
def needs(db, tmp_path, monkeypatch):
    atlas, lot = world(db, tmp_path, monkeypatch)
    aid = assess_lot(db, lot, atlas, ScriptedLLM(extraction, question), today=TODAY, emb=BagEmbedder(), rr=OverlapReranker(),
                     config=PipelineConfig("B4-test", agent=True, graph=False, corrective=False))
    v = db.execute("SELECT v.id, r.passage_id FROM verdict v JOIN requirement r ON r.id = v.requirement_id "
                   "WHERE v.assessment_id = %s AND v.status = 'needs_confirmation' LIMIT 1", (aid,)).fetchone()
    assert v, "the fixture needs a Needs-confirmation verdict"
    return db, atlas, v["id"], v["passage_id"], aid


def test_a_clean_draft_is_stored_with_its_clause_and_every_step_logged(needs):
    db, atlas, vid, pid, aid = needs
    text = "Could you confirm where the reference form mentioned in Appendix C can be found, as it is not in the published pack?"
    out = clarifier.draft(db, vid, atlas, ScriptedLLM(extraction, scripted(text)), "sam@example.test")
    assert out["status"] == "draft" and out["text"] == text and out["cited"]["passage_id"] == pid
    run = db.execute("SELECT * FROM agent_run WHERE role = 'clarifier' ORDER BY id DESC LIMIT 1").fetchone()
    steps = db.execute("SELECT tool FROM agent_step WHERE run_id = %s ORDER BY step", (run["id"],)).fetchall()
    assert [s["tool"] for s in steps] == ["read_verdict", "read_deadlines", "draft_question"]
    assert clarifier.latest(db, vid, atlas)["id"] == out["id"]
    assert db.execute("SELECT count(*) n FROM verdict WHERE assessment_id = %s", (aid,)).fetchone()["n"] > 0, "verdicts untouched"


def test_a_draft_that_reveals_a_profile_value_is_blocked_and_never_shown(needs):
    db, atlas, vid, _, _ = needs
    private = sorted(v for v in clarifier.private_values(db, atlas) if v.replace(".", "").isdigit() and len(v) >= 5)[0]
    out = clarifier.draft(db, vid, atlas, ScriptedLLM(extraction, scripted(f"Our figure is {private}; is that acceptable?")), "sam@example.test")
    assert out["status"] == "blocked" and out["text"] is None and "private profile values" in out["reason"]
    stored = db.execute("SELECT text FROM clarification_draft WHERE id = %s", (out["id"],)).fetchone()
    assert stored["text"] is None, "the leaking text is not stored either"


def test_a_tool_outside_the_drafters_spec_is_refused_and_logged(needs):
    db, atlas, vid, _, _ = needs
    llm = ScriptedLLM(extraction, scripted("Could you clarify the clause on Appendix C?", extra=[("record_verdict", {"status": "met"})]))
    out = clarifier.draft(db, vid, atlas, llm, "sam@example.test")
    run = db.execute("SELECT outcome FROM agent_run WHERE role = 'clarifier' ORDER BY id DESC LIMIT 1").fetchone()
    assert out["status"] == "draft" and run["outcome"]["refused_tools"] == ["record_verdict"]


def test_only_needs_confirmation_and_only_this_supplier(needs):
    db, atlas, vid, _, aid = needs
    other = db.execute("SELECT v.id FROM verdict v WHERE v.assessment_id = %s AND v.status <> 'needs_confirmation' LIMIT 1", (aid,)).fetchone()
    if other:
        with pytest.raises(clarifier.ClarifierError):
            clarifier.draft(db, other["id"], atlas, ScriptedLLM(extraction, scripted("x")), "sam@example.test")
    pennine = db.execute("SELECT id FROM business_profile WHERE name = 'Pennine Seating'").fetchone()["id"]
    with pytest.raises(LookupError):
        clarifier.draft(db, vid, pennine, ScriptedLLM(extraction, scripted("x")), "p@example.test")
    assert clarifier.latest(db, vid, pennine) is None
