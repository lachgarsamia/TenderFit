"""The orchestrator (code routing) and the Verifier inside a real assessment run, with scripted answers."""
import pytest

from tenderfit.assessment.config import BASELINES, PipelineConfig
from tenderfit.assessment.pipeline import assess_lot
from tenderfit.calibration.store import CalibrationError
from tenderfit.documents import service
from tenderfit.ingest.importer import run_import
from tenderfit.profile.seed import seed
from tests import northfield
from tests.fakes import ScriptedLLM
from tests.test_agent import extraction, turn
from tests.test_importer import NOW, T0, T1, fake
from tests.test_pipeline import TODAY, portal
from tests.test_retrieval import BagEmbedder, OverlapReranker

pytestmark = pytest.mark.agent
TEAM = PipelineConfig("B8-test", agent=True, team=True, verifier=True)


class FakeNLI:
    def predict(self, pairs):
        return [(0.2, 0.7, 0.1) for _ in pairs]


def world(db, tmp_path, monkeypatch):
    monkeypatch.setattr(service.settings, "document_dir", str(tmp_path))
    atlas = seed(db)["Atlas Furniture"]
    run_import(db, fake([northfield.release()]), T0, T1, now=NOW)
    lot = db.execute("SELECT id FROM lot WHERE lot_no = '1'").fetchone()["id"]
    vid = db.execute("SELECT current_version_id v FROM opportunity").fetchone()["v"]
    service.process_version(db, vid, portal(northfield.pdf(northfield.SPEC_V1)))
    itt = next(x for x in service.inventory(db, vid)["documents"] if x["label"] == "Instructions to Tenderers")
    service.attach_upload(db, vid, "ITT.docx", northfield.itt_docx(), "sam", itt["id"])
    return atlas, lot


def question(messages):
    return turn(("raise_question", {"status": "needs_confirmation", "reason": "Appendix C form is not in the pack",
                                    "question": "Upload Appendix C?"}))


def test_orchestrator_dispatches_only_uncertain_requirements_within_the_lot_cap(db, tmp_path, monkeypatch):
    monkeypatch.setattr("tenderfit.agents.verifier.nli", lambda: FakeNLI())
    atlas, lot = world(db, tmp_path, monkeypatch)
    aid = assess_lot(db, lot, atlas, ScriptedLLM(extraction, question), today=TODAY, emb=BagEmbedder(), rr=OverlapReranker(),
                     config=TEAM)
    runs = db.execute("SELECT * FROM agent_run WHERE assessment_id = %s ORDER BY id", (aid,)).fetchall()
    root = runs[0]
    assert root["role"] == "orchestrator" and root["parent_run_id"] is None and root["status"] == "done"
    children = [r for r in runs[1:]]
    assert children and all(r["role"] == "investigator" and r["parent_run_id"] == root["id"] for r in children)
    dispatched = root["outcome"]["dispatched"]
    assert len(dispatched) == len(children)
    assert sum(d["budget_usd"] for d in dispatched[:1]) <= root["outcome"]["lot_cap_usd"]
    rule_settled = {r["requirement_id"] for r in db.execute(
        "SELECT requirement_id FROM verdict WHERE assessment_id = %s AND decided_by = 'rule' AND status <> 'unknown'", (aid,))}
    assert not rule_settled & {d["requirement_id"] for d in dispatched}, "never dispatch on a rule-settled requirement"
    steps = db.execute("SELECT count(*) n FROM agent_step WHERE run_id = ANY(%s)", ([c["id"] for c in children],)).fetchone()["n"]
    assert steps == len(children), "every investigator step is logged under its run"


def test_conformal_serving_refuses_without_a_matching_calibration(db, tmp_path, monkeypatch):
    atlas, lot = world(db, tmp_path, monkeypatch)
    monkeypatch.setattr("tenderfit.config.settings.conformal_alpha", 0.1)
    with pytest.raises(CalibrationError, match="no crc calibration"):
        assess_lot(db, lot, atlas, ScriptedLLM(extraction, question), today=TODAY, emb=BagEmbedder(), rr=OverlapReranker(),
                   config=BASELINES["B2"])


def test_new_arms_are_reachable_and_off_by_default():
    default = PipelineConfig("x")
    assert not (default.kg or default.ppr or default.team or default.verifier)
    assert BASELINES["B7"].ppr and BASELINES["B7"].kg and not BASELINES["B7"].team
    assert BASELINES["B8"].team and BASELINES["B8"].verifier and BASELINES["B8"].ppr
