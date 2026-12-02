import json
import math

import pytest

from tenderfit.eval.dataset import freeze, load
from tenderfit.eval.metrics import Item, accepted_met_error, evidence_recall_at_k, false_met_share, holm_adjust, kg_edge_prf, multi_hop_recall


def dataset(tmp_path):
    (tmp_path / "v1.json").write_text(json.dumps({"ocid": "ocds-a"}))
    (tmp_path / "v2.json").write_text(json.dumps({"ocid": "ocds-a"}))
    (tmp_path / "b.json").write_text(json.dumps({"ocid": "ocds-b"}))
    (tmp_path / "c.json").write_text(json.dumps({"ocid": "ocds-c"}))
    notices = [{"id": name, "releases": [release], "requirements": []}
               for name, release in [("a1", "v1.json"), ("a2", "v2.json"), ("b", "b.json"), ("c", "c.json")]]
    (tmp_path / "gold.json").write_text(json.dumps({"notices": notices}))
    (tmp_path / "splits.json").write_text(json.dumps({"state": "draft", "partitions": {"development": ["ocds-c"], "calibration": ["ocds-a"], "test": ["ocds-b"]}}))
    return tmp_path


def test_split_keeps_versions_together_and_detects_mutation(tmp_path):
    root = dataset(tmp_path)
    with pytest.raises(ValueError, match="not frozen"):
        load(root, "test")
    freeze(root)
    gold, meta = load(root, "calibration")
    assert [n["id"] for n in gold["notices"]] == ["a1", "a2"]
    assert len(meta["split_sha256"]) == 64
    with pytest.raises(ValueError, match="explicit"):
        load(root)
    (root / "v1.json").write_text('{"ocid":"ocds-a", "changed": true}')
    with pytest.raises(ValueError, match="changed"):
        load(root, "test")


def test_freeze_needs_a_development_partition_and_tuning_uses_only_it(tmp_path):
    root = dataset(tmp_path)
    path = root / "splits.json"
    manifest = json.loads(path.read_text())
    manifest["partitions"] = {"development": [], "calibration": ["ocds-a"], "test": ["ocds-b", "ocds-c"]}
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="development"):
        freeze(root)
    from tenderfit.eval.run import TUNING_SPLIT
    assert TUNING_SPLIT == "development"


def test_no_cross_split_leakage_or_path_escape(tmp_path):
    root = dataset(tmp_path)
    path = root / "splits.json"
    manifest = json.loads(path.read_text())
    manifest["partitions"]["test"].append("ocds-a")
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="leakage"):
        freeze(root)
    gold = json.loads((root / "gold.json").read_text())
    gold["notices"][0]["releases"] = ["../outside.json"]
    (root / "gold.json").write_text(json.dumps(gold))
    with pytest.raises(ValueError, match="outside"):
        freeze(root)


def test_retrieval_metrics_do_not_confuse_same_quote_in_wrong_document():
    gold = [{"document": "correct.pdf", "page": 2, "quote_contains": "at least five desks"}]
    wrong = {"document": "other.pdf", "page": 2, "text": "at least five desks"}
    right = {**wrong, "document": "correct.pdf"}
    assert evidence_recall_at_k([wrong], gold) == 0
    assert evidence_recall_at_k([wrong, right], gold, 1) == 0
    assert evidence_recall_at_k([wrong, right], gold, 2) == 1
    assert multi_hop_recall([{"hops": 1, "ranked": [], "gold": gold}]) == 0
    assert math.isnan(multi_hop_recall([{"hops": 0, "ranked": [], "gold": gold}]))


def test_risk_denominators_and_holm_are_explicit():
    items = [Item("a", "mandatory", "unknown", "met"), Item("b", "mandatory", "met", "met"), Item("c", "mandatory", "not_met", None)]
    assert false_met_share(items) == 1 / 3
    assert accepted_met_error(items) == .5
    assert holm_adjust({"a": .01, "b": .04, "c": .03}) == {"a": .03, "c": .06, "b": .06}
    assert kg_edge_prf([{"type": "REQUIRES", "object": "Threshold", "value": "5 GBP"}],
                       [{"type": "REQUIRES", "object": "Threshold", "value": "10 GBP"}])["f1"] == 0
