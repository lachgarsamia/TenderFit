"""Synthetic suppliers with known verdicts (tenderfit/eval/synth.py).

The expected verdicts are fixed by the case table, written from the verdict policy. The last test runs the rule engine on
the generated facts only to check the generator puts each requirement in the case it claims; the gold never comes from it."""
from datetime import date

import pytest

from tenderfit.eval import synth
from tenderfit.rules.engine import MET, NEEDS, NOT_MET, UNKNOWN, Condition, Context, Fact, evaluate

TODAY, DEADLINE = date(2023, 9, 1), date(2023, 10, 27)


def test_case_table_follows_the_verdict_policy():
    assert synth.expected("above", "amount")[0] == MET
    assert synth.expected("below", "amount")[0] == NOT_MET
    assert synth.expected("wrong_policy_type", "amount")[0] == UNKNOWN, "a policy of another type is not relevant: not a contradiction"
    assert synth.expected("expires_before_deadline", "amount")[0] == NEEDS
    assert synth.expected("missing", "amount")[0] == UNKNOWN
    assert synth.expected("declared_no_proof", "amount")[0] == NEEDS
    assert synth.expected("above", "workload")[0] == NEEDS, "declared workload must be confirmed for the lot (G3)"
    assert synth.expected("below", "workload")[0] == NOT_MET
    assert synth.expected("expires_before_deadline", "validity")[0] == NEEDS
    assert synth.expected("above", "region")[0] == MET and synth.expected("below", "region")[0] == NOT_MET
    assert synth.expected("declared_no_proof", "evidence")[0] == NEEDS
    with pytest.raises(KeyError):
        synth.expected("below", "evidence")  # holding a different certificate never contradicts a named one
    assert all(v[0] in (MET, NOT_MET, NEEDS, UNKNOWN) and v[1] for v in synth.EXPECTED.values())


def test_cases_only_apply_where_they_mean_something():
    assert "declared_no_proof" not in synth.applicable("amount", proof=False, insurance_type=None, dated=False)
    assert "wrong_policy_type" not in synth.applicable("amount", proof=True, insurance_type=None, dated=True)
    assert "wrong_policy_type" in synth.applicable("amount", proof=True, insurance_type="employers liability", dated=True)
    assert synth.applicable("region", proof=False, insurance_type=None, dated=False) == ["above", "below", "missing"]


def req(rid, statement, cond, category="other", obligation="mandatory", evidence_needed=(), **kw):
    return {"id": rid, "lot": "1", "statement": statement, "quote": statement, "category": category, "obligation": obligation,
            "condition": cond, "conditions": [{"condition": cond, "mandatory": True}] if cond is not None else [],
            "evidence_needed": list(evidence_needed), "equivalent_allowed": False, **kw}


REQS = [
    req("ins", "Employers liability insurance of at least £5,000,000", {"kind": "min_amount", "fact": "insurance.amount_gbp",
        "bound": 5000000, "qualifier": "employers liability"}, category="insurance"),
    req("turn", "Minimum annual turnover of £2,000,000", {"kind": "at_least", "fact": "financial.turnover_gbp", "bound": 2000000},
        category="financial", evidence_needed=["accounts"]),
    req("lead", "Deliver within 30 days of order", {"kind": "at_most", "fact": "capacity.lead_days", "bound": 30, "unit": "days"},
        category="delivery"),
    req("iso", "Hold ISO 9001", {"kind": "has_evidence", "fact": "certificate", "match": "ISO 9001"}, category="certificate"),
    req("reg", "Deliver in the North West", {"kind": "region_covered", "fact": "region", "bound": "lot.regions"}, category="delivery"),
    req("cyber", "Cyber Essentials valid at the deadline", {"kind": "valid_through", "fact": "registration", "match": "Cyber Essentials",
        "anchor": "notice.deadline"}, category="other", evidence_needed=["certificate"]),
    req("free", "Describe your approach to social value", None),
    req("exp", "Three contracts of similar size in the last five years", {"kind": "within_years", "fact": "experience", "years": 5},
        category="experience"),
    req("months", "Deliver within 2 months", {"kind": "at_most", "fact": "capacity.lead_days", "bound": 2, "unit": "months"}),
    req("pl", "Public liability insurance of £10,000,000", {"kind": "min_amount", "fact": "insurance.amount_gbp", "bound": 10000000,
        "qualifier": "public liability"}, category="insurance"),
]
PACK = {"id": "027655-2023", "ocid": "ocds-h6vhtk-040204", "deadline": DEADLINE.isoformat(), "releases": ["releases/x.json"],
        "lot_regions": {"1": ["UKD"]}}


def test_uncontrollable_requirements_are_listed_with_a_reason():
    notice, _ = synth.build_pack(PACK, REQS, TODAY)
    reasons = {e["id"]: e["reason"] for e in notice["not_controllable"]}
    assert reasons["free"].startswith("free text")
    assert reasons["exp"].startswith("experience narrative")
    assert "months" in reasons["months"]
    assert "shares the insurance fact" in reasons["pl"], "a second insurance requirement would share the first one's fact"
    assert {r["id"] for r in notice["requirements"]} == {"ins", "turn", "lead", "iso", "reg", "cyber"}


def test_three_suppliers_per_pack_with_case_verdict_and_fact_recorded():
    notice, profiles = synth.build_pack(PACK, REQS, TODAY)
    assert [p["name"] for p in profiles] == [f"synth-027655-2023-{t}" for t in synth.TIERS]
    assert all(p["synthetic"] and "SYNTHETIC" in p["description"] for p in profiles)
    for r in notice["requirements"]:
        assert set(r["verdicts"]) == {p["name"] for p in profiles}
        for name, rec in r["synthetic"].items():
            assert rec["case"] in synth.CASES and rec["why"]
            assert r["verdicts"][name] == synth.expected(rec["case"], r["family"])[0]
            assert (rec["fact"] is None) == (rec["case"] == "missing")
        assert r["confirmed"] is False, "nothing is confirmed until a person says so"
    strong = {r["id"]: r["verdicts"]["synth-027655-2023-strong"] for r in notice["requirements"]}
    assert strong["ins"] == MET and strong["lead"] == NEEDS
    weak = {r["id"]: r["verdicts"]["synth-027655-2023-weak"] for r in notice["requirements"]}
    assert weak["turn"] == NOT_MET and weak["iso"] == UNKNOWN


def _facts(profile: dict) -> list[Fact]:
    return [Fact(i + 1, f["attribute"], f["label"], f["value"], f["evidence_status"],
                 date.fromisoformat(f["valid_until"]) if f.get("valid_until") else None,
                 date.fromisoformat(f["confirm_by"]) if f.get("confirm_by") else None,
                 date.fromisoformat(f["confirmed_at"]) if f.get("confirmed_at") else None)
            for i, f in enumerate(profile["facts"])]


def test_generated_facts_land_in_the_intended_case():
    """A generator check, not the gold: the rule engine must reach the case verdict on each generated profile."""
    reqs = [r for r in REQS if r["id"] not in ("pl",)]
    notice, profiles = synth.build_pack(PACK, reqs, TODAY)
    ctx = Context(TODAY, {"notice.deadline": DEADLINE, "lot.regions": ["UKD"]})
    by_id = {r["id"]: r for r in reqs}
    for p in profiles:
        facts = _facts(p)
        for g in notice["requirements"]:
            r = by_id[g["id"]]
            got = evaluate(Condition(**r["condition"]), facts, ctx, category=r["category"], proof_needed=bool(r["evidence_needed"]),
                           requirement=r["statement"], equivalent_allowed=False)
            assert got.status == g["verdicts"][p["name"]], (p["name"], g["id"], g["synthetic"][p["name"]], got.reason)


def test_the_dataset_date_must_precede_the_deadline():
    with pytest.raises(ValueError, match="before the deadline"):
        synth.build_pack(PACK, REQS, DEADLINE)


def _with_amendment(new_deadline: str, label: str = "Time limit"):
    return {**PACK, "amendments": [{"release": "releases/y.json", "notice": "029049-2023", "new_deadline": new_deadline,
                                    "changes": [{"label": label, "old": DEADLINE.isoformat(), "new": new_deadline}]}]}


def test_a_later_deadline_keeps_an_expiring_fact_unconfirmed():
    notice, _ = synth.build_pack(_with_amendment("2023-11-10"), REQS, TODAY)
    am = notice["amendments"][0]
    assert "cyber" in am["affected"], "a requirement anchored to the deadline is affected by a deadline change"
    for r in notice["requirements"]:
        assert r["verdicts_after"] == r["verdicts"], "extending the deadline cannot make an expiring fact valid"


def test_a_shorter_deadline_inside_the_validity_turns_the_expiring_case_met():
    notice, _ = synth.build_pack(_with_amendment("2023-09-05"), REQS, TODAY)
    moved = [(r["id"], n) for r in notice["requirements"] for n, rec in r["synthetic"].items()
             if rec["case"] == "expires_before_deadline"]
    assert moved
    for rid, name in moved:
        r = next(x for x in notice["requirements"] if x["id"] == rid)
        assert r["verdicts"][name] == NEEDS and r["verdicts_after"][name] == MET


def test_an_amendment_that_changes_wording_is_left_to_a_person():
    notice, _ = synth.build_pack(_with_amendment("2023-11-10", label="Description of the procurement"), REQS, TODAY)
    assert notice["amendments"] == []
    assert any(e["reason"].startswith("the amendment changes more") for e in notice["not_controllable"])
