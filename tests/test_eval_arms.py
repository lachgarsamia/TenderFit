"""Arm comparison against B1: paired on the same units, clustered by procurement, Holm over the whole family."""
from tenderfit.eval import metrics as m
from tenderfit.eval.run import ARM_METRICS, LotResult, arm_tests, report


def lots(pred_for: dict[str, str]) -> list[LotResult]:
    out = []
    for p in range(12):
        items = [m.Item(f"r{i}", "mandatory", gold, pred_for.get(gold, gold)) for i, gold in
                 enumerate(["met", "not_met", "unknown", "needs_confirmation"])]
        r = LotResult(f"n{p}", "1", "synth-strong", items, False, "", False, 0.01, 1.0, 0, 0, 0)
        r.procurement = f"ocds-{p}"
        out.append(r)
    return out


def test_every_arm_and_metric_is_compared_and_holm_adjusted():
    results = {"B1": lots({"unknown": "met"}), "B3": lots({}), "B8": lots({"unknown": "met", "not_met": "met"})}
    t = arm_tests(results)
    assert set(t) == {f"{arm}:{name}" for arm in ("B3", "B8") for name in ARM_METRICS}
    assert t["B3:false_met_rate"]["diff"] < 0, "B3 makes no false Met where B1 makes one"
    assert all(t[k]["p_holm"] >= t[k]["p"] for k in t)
    text = report(__import__("pathlib").Path("x"), {"B1": {"lots": 12}}, [], "REAL tenders, SYNTHETIC suppliers.", t)
    assert "Holm" in text and "B8:false_met_rate" in text


def test_no_baseline_no_comparison():
    assert arm_tests({"B3": lots({})}) == {}


def test_bootstrap_reports_a_p_value():
    r = m.paired_bootstrap(list(range(40)), lambda xs: sum(xs) / len(xs), lambda u: 0, lambda u: 1, n=200)
    assert r["p"] == 0.0 and r["lo"] == 1.0
