"""The LLM judge is an evaluation-only second opinion: scored against NLI, never imported by serving code."""
import re
from pathlib import Path

import pytest

from tenderfit.eval.judge import agreement, judge, nli_label
from tests.fakes import ScriptedLLM

ROOT = Path(__file__).resolve().parent.parent


def test_nli_scores_map_to_the_judges_labels():
    assert nli_label((0.9, 0.05, 0.05)) == "supported"
    assert nli_label((0.3, 0.1, 0.6)) == "contradicted"
    assert nli_label((0.4, 0.5, 0.1)) == "unsupported"


def test_judge_labels_and_agreement():
    answers = iter(["supported", "unsupported", "contradicted", "supported"])
    llm = ScriptedLLM(lambda role, user, schema: {"label": next(answers)})
    pairs = [("Cover of 5m is required.", "5m cover is required.")] * 4
    labels = judge(llm, pairs)
    assert labels == ["supported", "unsupported", "contradicted", "supported"]
    assert all("<tender_passage>" in u and "<claim>" in u for u in llm.users)
    out = agreement(["supported", "unsupported", "unsupported", "unsupported"], labels)
    assert out["n"] == 4 and out["agreement"] == 0.5 and out["binary_agreement"] == 0.75
    assert out["confusion"]["unsupported|contradicted"] == 1
    with pytest.raises(ValueError):
        judge(ScriptedLLM(lambda r, u, s: {"label": "maybe"}), pairs[:1])


def test_no_serving_module_imports_the_judge():
    serving = [p for d in ("assessment", "agents", "api", "agent", "simulation", "jobs") for p in (ROOT / "tenderfit" / d).rglob("*.py")]
    offenders = [str(p) for p in serving if re.search(r"tenderfit\.eval\.judge|from tenderfit\.eval import judge", p.read_text())]
    assert offenders == []
