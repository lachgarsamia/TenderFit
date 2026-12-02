"""Human confirmation of the synthetic gold: nothing counts until a person says yes."""
import csv
import json
from datetime import date

from tenderfit.eval import confirm, synth
from tests.test_synth import PACK, REQS


def _dataset(tmp_path):
    notice, profiles = synth.build_pack(PACK, REQS, date(2023, 9, 1))
    (tmp_path / "gold.json").write_text(json.dumps({"version": "t", "kind": "real-tenders-synthetic-suppliers", "notices": [notice]}))
    return tmp_path, notice


def test_unconfirmed_synthetic_gold_is_not_scored_but_hand_labels_are():
    assert confirm.counted({"id": "r1"}) is True
    assert confirm.counted({"id": "r1", "confirmed": False}) is False
    assert confirm.counted({"id": "r1", "confirmed": True}) is True


def test_interactive_confirmation_records_who_and_when_and_saves_each_answer(tmp_path):
    ds, notice = _dataset(tmp_path)
    answers = iter(["y", "n", "wrong quote", "s", "q"])
    out = confirm.confirm(ds, "annotator-a", ask=lambda _: next(answers), say=lambda _: None)
    gold = json.loads((ds / "gold.json").read_text())
    r = gold["notices"][0]["requirements"]
    assert r[0]["confirmed"] is True and r[0]["confirmed_by"] == "annotator-a" and r[0]["confirmed_at"]
    assert r[1]["confirmed"] is False and r[1]["rejected_by"] == "annotator-a" and r[1]["rejected_reason"] == "wrong quote"
    assert r[2]["confirmed"] is False and "rejected_by" not in r[2]
    assert out == {"requirements": len(notice["requirements"]), "confirmed": 1, "rejected": 1,
                   "not_controllable": len(notice["not_controllable"]), "pending": len(notice["requirements"]) - 2}


def test_blind_export_hides_the_answer_and_import_feeds_kappa(tmp_path):
    ds, notice = _dataset(tmp_path)
    blind = tmp_path / "a.csv"
    rows = confirm.export(ds, blind, blind=True, packs=8)
    assert rows == 3 * len(notice["requirements"])
    data = list(csv.DictReader(blind.open()))
    assert all(r["case"] == "" and r["expected_verdict"] == "" for r in data)
    for r in data:
        r["your_verdict"], r["confirm_y_n"] = "Unknown", "y"
    with blind.open("w", newline="") as fh:
        w = csv.DictWriter(fh, confirm.FIELDS)
        w.writeheader()
        w.writerows(data)
    out = confirm.import_csv(ds, blind, "annotator-a", tmp_path / "annot-a.json")
    assert out["confirmed"] == len(notice["requirements"]) and out["pending"] == 0
    annot = json.loads((tmp_path / "annot-a.json").read_text())
    assert annot["annotator"] == "annotator-a"
    assert all(v == "Unknown" for n in annot["notices"] for r in n["requirements"] for v in r["verdicts"].values())
    gold = json.loads((ds / "gold.json").read_text())
    assert gold["notices"][0]["requirements"][0]["verdicts"] == notice["requirements"][0]["verdicts"], "labels never change the gold"


def test_an_unknown_verdict_word_is_refused(tmp_path):
    ds, _ = _dataset(tmp_path)
    f = tmp_path / "x.csv"
    confirm.export(ds, f)
    data = list(csv.DictReader(f.open()))
    data[0]["your_verdict"] = "Probably fine"
    with f.open("w", newline="") as fh:
        w = csv.DictWriter(fh, confirm.FIELDS)
        w.writeheader()
        w.writerows(data)
    try:
        confirm.import_csv(ds, f, "x")
    except SystemExit as e:
        assert "Probably fine" in str(e)
    else:
        raise AssertionError("an unknown verdict must be refused")
