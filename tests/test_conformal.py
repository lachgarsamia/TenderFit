import random

import pytest

from tenderfit.assessment.pipeline import BELOW_THRESHOLD, Decision, _calibrate
from tenderfit.calibration import store
from tenderfit.calibration.conformal import DEFAULT_ALPHA, Infeasible, Threshold, confidence, crc, ltt, min_packs, pack_loss, realised


def synthetic_pack(rng: random.Random, n: int) -> list:
    """Verdicts whose chance of being wrong falls as the score rises: P(gold != met | s) = 0.6 * (1 - s)."""
    pack = []
    for _ in range(n):
        if rng.random() < 0.3:
            pack.append(("not_met", None, "not_met"))
            continue
        s = round(rng.random(), 3)
        pack.append(("met", s, "not_met" if rng.random() < 0.6 * (1 - s) else "met"))
    return pack


def test_crc_controls_expected_false_met_risk_over_random_splits():
    """Over 1,000 random calibration/test splits the realised risk on a new pack averages at most alpha (plus Monte Carlo
    error). Coverage is in expectation, so the mean is what is bounded."""
    rng = random.Random(2026)
    alpha, risks = 0.10, []
    for _ in range(1000):
        packs = [synthetic_pack(rng, rng.randint(5, 25)) for _ in range(31)]
        t = crc(packs[:30], alpha)
        risks.append(pack_loss(packs[30], t.lambda_hat))
    mean = sum(risks) / len(risks)
    assert mean <= alpha + 0.01, mean


def test_ltt_bounds_error_among_accepted_met_with_high_probability():
    rng = random.Random(9)
    alpha, delta, bad = 0.15, 0.1, 0
    for _ in range(300):
        cal = [synthetic_pack(rng, 20) for _ in range(15)]
        test = [synthetic_pack(rng, 200) for _ in range(5)]
        t = ltt(cal, alpha, delta)
        err = realised(test, t.lambda_hat)["accepted_error"]
        bad += t.lambda_hat is not None and err > alpha + 0.03
    assert bad / 300 <= delta


def test_loss_is_non_increasing_and_none_accepts_no_met():
    pack = [("met", 0.2, "not_met"), ("met", 0.9, "met"), ("met", 0.6, "not_met"), ("not_met", None, "not_met")]
    losses = [pack_loss(pack, lam) for lam in (0.0, 0.3, 0.7, 1.0)]
    assert losses == sorted(losses, reverse=True) and losses[0] == 0.5
    assert pack_loss(pack, None) == 0.0


def test_too_few_packs_for_alpha_is_reported_not_hidden():
    with pytest.raises(Infeasible, match=r"K >= 19"):
        crc([[("met", 1.0, "met")]] * 15, 0.05)  # 1/16 > 0.05: the finding the spec warns about
    assert min_packs(0.05) == 19 and min_packs(0.10) == 9 and DEFAULT_ALPHA == 0.10
    assert crc([[("met", 1.0, "met")]] * 15, DEFAULT_ALPHA).lambda_hat is not None
    crc([[("met", 1.0, "met")]] * 19, 0.05)  # exactly feasible at K = 19
    t = crc([[("met", 0.5, "not_met")]] * 15, 0.07)
    assert t.lambda_hat is None  # every model Met would be lowered


def test_score_formula_is_fixed():
    assert confidence("rule", "met", None, None) == 1.0
    assert confidence("model", "met", 0.8, 0.6) == 0.6
    assert confidence("agent", "met", None, 0.9) == 0.0  # agreement is never assumed
    assert confidence("model", "not_met", 1.0, 1.0) is None


def test_pipeline_lowers_met_below_threshold_and_records_why():
    d = Decision("met", "Holds the certificate.", "model", basis="documents", agreement=0.6, entailment=0.9)
    _calibrate(d, {"lambda_hat": 0.8})
    assert d.status == "needs_confirmation" and BELOW_THRESHOLD in d.reason and d.confidence == 0.6
    kept = Decision("met", "Rule satisfied.", "rule")
    _calibrate(kept, {"lambda_hat": 0.8})
    assert kept.status == "met" and kept.confidence == 1.0
    none = Decision("met", "x", "model", agreement=1.0)
    _calibrate(none, {"lambda_hat": None})
    assert none.status == "needs_confirmation"


def test_serving_refuses_a_threshold_for_another_arm_or_model(db):
    store.save(db, Threshold("crc", 0.1, 0.7, 20), "B8", "claude-opus-5-5", "split", "data")
    assert store.threshold(db, "B8", "claude-opus-5-5", "crc", 0.1)["lambda_hat"] == 0.7
    for args in (("B5", "claude-opus-5-5", "crc", 0.1), ("B8", "claude-haiku-5-5", "crc", 0.1),
                 ("B8", "claude-opus-5-5", "ltt", 0.1), ("B8", "claude-opus-5-5", "crc", 0.05)):
        with pytest.raises(store.CalibrationError):
            store.threshold(db, *args)


def test_calibration_cli_refuses_the_wrong_split(tmp_path, capsys, monkeypatch):
    import json
    import sys

    from tenderfit.calibration.__main__ import main
    lots = [{"notice": f"n{k}", "procurement": f"ocds-{k}", "items": [{"pred": "met", "score": 0.9, "gold": "met"}]} for k in range(25)]
    report = tmp_path / "r.json"
    report.write_text(json.dumps({"metadata": {"split": "test", "split_sha256": "x", "dataset_sha256": "y", "model": "m"},
                                  "lots": {"B8": lots}}))
    monkeypatch.setattr(sys, "argv", ["x", "calibrate", str(report), "--arm", "B8", "--alpha", "0.1"])
    with pytest.raises(SystemExit, match="calibration"):
        main()
    report.write_text(json.dumps({"metadata": {"split": "calibration", "split_sha256": "x", "dataset_sha256": "y", "model": "m"},
                                  "lots": {"B8": lots}}))
    main()
    out = json.loads(capsys.readouterr().out)
    assert out["lambda_hat"] == 0.0 and out["packs"] == 25
    monkeypatch.setattr(sys, "argv", ["x", "realise", str(report), "--arm", "B8", "--lambda", "0.5"])
    with pytest.raises(SystemExit, match="held-out"):
        main()
