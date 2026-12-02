"""Synthetic suppliers with known verdicts, built around the requirements of REAL tenders.

The tenders are real (Find a Tender notices and their documents). The suppliers are SYNTHETIC: for each requirement whose
condition the rule engine can read, the generator writes the supplier fact that puts it in a chosen case, so the correct
verdict is known by construction. The expected verdict comes from the case definition below, written from TenderFit's
verdict policy (docs/ARCHITECTURE.md, "Verdict policy"), never from running the rule engine: otherwise the test would be
circular. Requirements it cannot control (free text, experience narratives, several conditions, a bound it cannot see) are
excluded from accuracy and listed with their reason.

    python -m tenderfit.eval synth <dataset>        # packs/<notice>/requirements.json + pack.json -> gold.json, profiles/

Verdict policy (the combination law), as stated in docs/ARCHITECTURE.md:
  Met                 every mandatory condition satisfied by a current, compatible fact; proof where the buyer asks for it.
  Not met             an explicit, current, relevant fact contradicts it.
  Needs confirmation  support exists but must be confirmed, or the facts or the documents disagree.
  Unknown             nothing in the profile or documents settles it.
"""
import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from tenderfit.rules.engine import INSURANCE_TYPES, MET, NEEDS, NOT_MET, PROOF_CATEGORIES, UNKNOWN, insurance_type_in

CASES = ("above", "below", "wrong_policy_type", "expires_before_deadline", "missing", "declared_no_proof")
FAMILIES = ("amount", "workload", "validity", "region", "evidence")
WORKLOAD = {"capacity", "workload", "staff", "installation_slots"}
YEARLY = {"region", "product", "registration", "service"}  # declared facts re-confirmed yearly; others need no confirmation date
DAY_UNITS = {None, "", "day", "days", "calendar day", "calendar days", "week", "weeks"}

# Case -> expected verdict, per family. Each entry cites the policy clause that decides it.
EXPECTED: dict[tuple[str, str], tuple[str, str]] = {
    # amounts and thresholds (turnover, insurance cover, quantities, lead times that are not declared workload)
    ("above", "amount"): (MET, "a current, compatible fact satisfies the bound (with a document on file where proof is asked)"),
    ("below", "amount"): (NOT_MET, "an explicit, current, relevant fact contradicts the bound"),
    ("wrong_policy_type", "amount"): (UNKNOWN, "a policy of another type is not relevant to this requirement, so it neither "
                                               "contradicts nor supports it: nothing settles it"),
    ("expires_before_deadline", "amount"): (NEEDS, "support exists but the fact ends before the deadline, so it must be confirmed"),
    ("missing", "amount"): (UNKNOWN, "nothing in the profile settles it"),
    ("declared_no_proof", "amount"): (NEEDS, "support exists on a declaration only, and the buyer asks for proof"),
    # declared workload (capacity, lead time, staff): support must be confirmed for this lot (gate G3)
    ("above", "workload"): (NEEDS, "support exists, but declared workload must be confirmed for this lot"),
    ("below", "workload"): (NOT_MET, "an explicit, current, relevant fact contradicts the bound"),
    ("missing", "workload"): (UNKNOWN, "nothing in the profile settles it"),
    # validity at the deadline (a certificate or policy that must still be valid)
    ("above", "validity"): (MET, "a current fact is valid past the date, with a document on file"),
    ("expires_before_deadline", "validity"): (NEEDS, "support exists but ends before the required date: a renewal must be confirmed"),
    ("missing", "validity"): (UNKNOWN, "nothing in the profile settles it"),
    ("declared_no_proof", "validity"): (NEEDS, "support exists on a declaration only, and the buyer asks for proof"),
    # delivery regions
    ("above", "region"): (MET, "a current fact covers every delivery region of the lot"),
    ("below", "region"): (NOT_MET, "an explicit, current fact lists regions that do not cover the lot"),
    ("missing", "region"): (UNKNOWN, "nothing in the profile settles it"),
    # evidence on file (a named certificate, standard or registration)
    ("above", "evidence"): (MET, "the named evidence is held, current, with a document on file"),
    ("expires_before_deadline", "evidence"): (NEEDS, "the evidence is held but expires before the deadline"),
    ("missing", "evidence"): (UNKNOWN, "nothing in the profile settles it"),
    ("declared_no_proof", "evidence"): (NEEDS, "the evidence is declared only, and the buyer asks for proof"),
}


def expected(case: str, family: str) -> tuple[str, str]:
    """(verdict, policy reason) for a case in a family. KeyError for a case that does not apply to the family."""
    return EXPECTED[(case, family)]


def applicable(family: str, *, proof: bool, insurance_type: str | None, dated: bool) -> list[str]:
    """Cases this requirement can be put in. declared_no_proof needs a buyer who asks for proof; wrong_policy_type needs an
    insurance requirement naming one policy type; expires_before_deadline needs a fact that can carry an expiry date."""
    out = []
    for case in CASES:
        if (case, family) not in EXPECTED:
            continue
        if case == "declared_no_proof" and not proof:
            continue
        if case == "wrong_policy_type" and not insurance_type:
            continue
        if case == "expires_before_deadline" and not dated:
            continue
        out.append(case)
    return out


@dataclass
class Control:
    """How one requirement is controlled: the condition, its family, the attribute its fact carries."""
    req: dict
    cond: dict
    family: str
    attribute: str
    proof: bool
    insurance_type: str | None = None
    cases: list[str] = field(default_factory=list)


def _mandatory_conditions(req: dict) -> list[dict | None]:
    conds = [c for c in req.get("conditions", []) if c.get("mandatory", True)]
    if conds:
        return [c.get("condition") for c in conds]
    return [req.get("condition")] if "condition" in req else [None]


def classify(req: dict, lot_regions: list[str]) -> Control | str:
    """A Control, or the reason the requirement is not controllable."""
    if req.get("obligation") not in ("mandatory", "scored"):
        return "informational: no verdict to score"
    conds = _mandatory_conditions(req)
    if len(conds) != 1:
        return f"{len(conds)} mandatory conditions: the generator controls one condition per requirement"
    c = conds[0]
    if not c:
        return "free text: no machine-checkable condition"
    kind, fact = c.get("kind"), str(c.get("fact", ""))
    attribute = fact.split(".")[0]
    proof = req.get("category") in PROOF_CATEGORIES or bool(req.get("evidence_needed"))
    if kind == "within_years" or attribute == "experience" or req.get("category") == "experience":
        return "experience narrative: contract history cannot be controlled by one fact"
    if kind in ("at_least", "at_most", "min_amount"):
        if not isinstance(c.get("bound"), (int, float)) or isinstance(c.get("bound"), bool) or c["bound"] < 0:
            return "the bound is not a number stated in the requirement"
        if "." not in fact:
            return "the condition names no value field"
        if fact.endswith("lead_days") and (c.get("unit") or "").lower() not in DAY_UNITS:
            return f"lead time stated in {c.get('unit')}, which has no exact conversion to days"
        ins = None
        if attribute == "insurance":
            ins = insurance_type_in(c.get("qualifier")) or insurance_type_in(req.get("statement"))
            if not ins:
                return "insurance requirement without one identifiable policy type"
        family = "workload" if attribute in WORKLOAD else "amount"
        return Control(req, c, family, attribute, proof, ins)
    if kind == "valid_through":
        if c.get("anchor") not in ("notice.deadline", None) and not _iso(c.get("anchor")):
            return "the date it must stay valid until is not in the requirement"
        if not c.get("match"):
            return "the condition does not name the evidence that must stay valid"
        ins = insurance_type_in(c.get("qualifier")) or insurance_type_in(c.get("match")) or insurance_type_in(req.get("statement"))
        if attribute == "insurance" and not ins:
            return "insurance requirement without one identifiable policy type"
        return Control(req, c, "validity", attribute, proof, ins if attribute == "insurance" else None)
    if kind == "region_covered":
        if not lot_regions:
            return "the notice states no delivery region for the lot"
        return Control(req, c, "region", attribute or "region", False)
    if kind == "has_evidence":
        if not (c.get("match") or "").strip():
            return "the condition does not say which evidence is required"
        if req.get("equivalent_allowed"):
            return "an equivalent is allowed: whether an alternative counts is the buyer's call"
        ins = insurance_type_in(c.get("qualifier")) or insurance_type_in(c.get("match")) or insurance_type_in(req.get("statement"))
        if attribute == "insurance" and not ins:
            return "insurance requirement without one identifiable policy type"
        return Control(req, c, "evidence", attribute, proof, ins if attribute == "insurance" else None)
    return f"condition kind {kind} is not controlled"


def _iso(v) -> date | None:
    try:
        return date.fromisoformat(v) if isinstance(v, str) else None
    except ValueError:
        return None


def _value_key(c: dict) -> str:
    return str(c["fact"]).split(".", 1)[1]


def make_fact(ctl: Control, case: str, *, today: date, deadline: date, lot_regions: list[str]) -> dict | None:
    """The supplier fact that puts the requirement in this case; None for `missing`."""
    if case == "missing":
        return None
    c = ctl.cond
    confirmed = today - timedelta(days=10)
    later = deadline + timedelta(days=365)
    expiring = today + max(1, (deadline - today).days // 2) * timedelta(days=1)
    doc = "declared" if case == "declared_no_proof" else ("document_on_file" if ctl.proof or ctl.family in ("validity", "evidence") else "declared")
    fact: dict = {"attribute": ctl.attribute, "evidence_status": doc,
                  "confirmed_at": confirmed.isoformat() if ctl.attribute in YEARLY | WORKLOAD else None,
                  "valid_until": None}
    if ctl.attribute in WORKLOAD:
        fact["confirm_by"] = (today + timedelta(days=20)).isoformat()
    if ctl.family in ("amount", "workload"):
        bound = float(c["bound"])
        at_least = c["kind"] in ("at_least", "min_amount")
        if case == "below":
            v = bound * 0.5 if at_least else bound * 2 + 1
        else:
            v = bound * 2 + 1 if at_least else bound * 0.5
        v = round(v, 2)
        value: dict = {_value_key(c): v}
        scope = c.get("qualifier") or ctl.req.get("statement", "")
        if ctl.attribute == "insurance":
            kind = str(ctl.insurance_type if case != "wrong_policy_type" else next(t for t in INSURANCE_TYPES if t != ctl.insurance_type))
            value["type"] = kind
            fact["label"] = f"{kind.title()} insurance"
        else:
            value["scope"] = scope
            fact["label"] = f"{ctl.attribute} {_value_key(c).replace('_', ' ')} {v:g}"
        if ctl.attribute != "insurance" and ctl.attribute not in WORKLOAD:
            fact["label"] = f"{ctl.attribute.replace('_', ' ')}: {_value_key(c).replace('_', ' ')} {v:g}"
        fact["value"] = value
        fact["valid_until"] = (expiring if case == "expires_before_deadline" else later).isoformat() if ctl.attribute == "insurance" or case == "expires_before_deadline" else None
        return fact
    if ctl.family == "region":
        fact.update(attribute="region", label="Synthetic delivery regions", evidence_status="declared",
                    confirmed_at=confirmed.isoformat(),
                    value={"itl": list(lot_regions) if case == "above" else [_elsewhere(lot_regions)]})
        return fact
    # validity and evidence: a named document
    match = str(c.get("match")).strip()
    anchor = _iso(c.get("anchor")) or deadline
    fact["label"] = match
    fact["value"] = {"name": match}
    if c.get("qualifier"):
        fact["value"]["scope"] = c["qualifier"]
    if ctl.attribute == "insurance" and ctl.insurance_type:
        fact["value"]["type"] = ctl.insurance_type
    fact["valid_until"] = (expiring if case == "expires_before_deadline" else max(later, anchor + timedelta(days=365))).isoformat()
    return fact


def _elsewhere(regions: list[str]) -> str:
    """An ITL region that covers none of the lot's (UKN, Northern Ireland, unless the lot is there)."""
    for r in ("UKN", "UKM", "UKK", "UKI"):
        if not any(x.startswith(r) or r.startswith(x) for x in regions):
            return r
    return "UKZ"


TIERS = ("strong", "borderline", "weak")


def assign(tier: str, cases: list[str], i: int) -> str:
    """strong: above. weak: below, else missing. borderline: cycles through the cases that need a person (expiring,
    declared without proof, wrong policy type, missing), else above."""
    if tier == "strong":
        return "above" if "above" in cases else cases[0]
    if tier == "weak":
        return "below" if "below" in cases else "missing"
    mixed = [c for c in ("expires_before_deadline", "declared_no_proof", "wrong_policy_type", "missing") if c in cases]
    return mixed[i % len(mixed)] if mixed else "above"


def build_pack(pack: dict, requirements: list[dict], today: date) -> tuple[dict, list[dict]]:
    """One gold notice and its three synthetic supplier profiles. A pack may carry its own assessment date (`today`)."""
    today = date.fromisoformat(pack["today"]) if pack.get("today") else today
    deadline = date.fromisoformat(pack["deadline"][:10])
    if (deadline - today).days < 2:
        raise ValueError(f"{pack['id']}: the dataset date must be at least two days before the deadline {deadline}")
    controls: list[Control] = []
    excluded = []
    by_attribute: dict[str, str] = {}
    for req in requirements:
        if not req.get("accepted", True) or not req.get("quote_verified", True):
            continue
        regions = pack.get("lot_regions", {}).get(str(req.get("lot") or "1"), [])
        ctl = classify(req, regions)
        if isinstance(ctl, str):
            excluded.append({"id": req["id"], "statement": req["statement"], "reason": ctl})
            continue
        owner = by_attribute.get(ctl.attribute)
        if owner is not None:
            excluded.append({"id": req["id"], "statement": req["statement"],
                             "reason": f"shares the {ctl.attribute} fact with {owner}: one fact cannot be put in two cases"})
            continue
        by_attribute[ctl.attribute] = req["id"]
        ctl.cases = applicable(ctl.family, proof=ctl.proof, insurance_type=ctl.insurance_type,
                               dated=ctl.family in ("validity", "evidence") or ctl.attribute == "insurance")
        controls.append(ctl)
    names = {t: f"synth-{pack['id']}-{t}" for t in TIERS}
    profiles: dict[str, dict] = {t: {"name": names[t], "regions": [], "description": f"SYNTHETIC supplier ({t}) generated for real notice {pack['id']}",
                    "synthetic": True, "facts": []} for t in TIERS}
    gold_reqs = []
    for i, ctl in enumerate(controls):
        req = ctl.req
        entry = {"id": req["id"], "lot": str(req.get("lot") or "1"), "statement": req["statement"],
                 "quote_contains": " ".join(req["quote"].split()[:12]), "obligation": req.get("obligation", "mandatory"),
                 "category": req.get("category"), "hard": False, "confirmed": bool(req.get("confirmed_by")),
                 "confirmed_by": req.get("confirmed_by"), "confirmed_at": req.get("confirmed_at"),
                 "condition": ctl.cond, "family": ctl.family, "verdicts": {}, "synthetic": {}}
        for tier in TIERS:
            case = assign(tier, ctl.cases, i)
            verdict, why = expected(case, ctl.family)
            regions = pack.get("lot_regions", {}).get(entry["lot"], [])
            fact = make_fact(ctl, case, today=today, deadline=deadline, lot_regions=regions)
            if fact:
                profiles[tier]["facts"].append(fact)
            entry["verdicts"][names[tier]] = verdict
            entry["synthetic"][names[tier]] = {"case": case, "fact": fact["label"] if fact else None, "why": why}
        gold_reqs.append(entry)
    lots = sorted({e["lot"] for e in gold_reqs} or {"1"})
    amendments, skipped = amendment_gold(pack, gold_reqs, profiles, deadline)
    excluded += skipped
    notice = {"id": pack["id"], "ocid": pack.get("ocid"), "today": today.isoformat(), "releases": pack["releases"], "amendments": amendments,
              "documents": pack.get("documents", {}), "uploads": [], "confirm_none": [], "essential_documents": pack.get("essential_documents", []),
              "lots": {lot: {"profiles": {names[t]: {"relevant": True} for t in TIERS}} for lot in lots},
              "requirements": gold_reqs, "not_controllable": excluded}
    return notice, list(profiles.values())


DEADLINE_LABELS = ("time limit", "conditions for opening", "date of opening")


def amendment_gold(pack: dict, gold_reqs: list[dict], profiles: dict, deadline: date) -> tuple[list[dict], list[dict]]:
    """Gold for real amendments that only move the deadline (F14 "Time limit" changes), decided by the case definitions:
    the requirements anchored to the deadline are the affected set, and a fact that expired before the old deadline is
    Met after the change only if its own validity covers the new deadline. Other amendments change the buyer's wording,
    which a person must read: they are kept out of the gold and listed."""
    out, skipped = [], []
    for am in pack.get("amendments", []):
        changes = am.get("changes", [])
        new = _iso(str(am.get("new_deadline", ""))[:10])
        if am.get("unusable"):
            skipped.append({"id": f"amendment {am.get('notice', am.get('release'))}", "statement": "", "reason": am["unusable"]})
            continue
        if not changes or new is None or not all(any(k in c.get("label", "").lower() for k in DEADLINE_LABELS) for c in changes):
            skipped.append({"id": f"amendment {am.get('notice', am.get('release'))}", "statement": "; ".join(
                c.get("label", "") for c in changes), "reason": "the amendment changes more than the deadline: a person must read it"})
            continue
        affected = []
        for r in gold_reqs:
            if r["condition"].get("kind") == "valid_through" and r["condition"].get("anchor") in (None, "notice.deadline") \
                    or r["synthetic"] and any(rec["case"] == "expires_before_deadline" for rec in r["synthetic"].values()):
                affected.append(r["id"])
            r.setdefault("verdicts_after", {})
            for name, rec in r["synthetic"].items():
                case = rec["case"]
                if case == "expires_before_deadline":
                    fact = next(f for p in profiles.values() if p["name"] == name for f in p["facts"] if f["label"] == rec["fact"])
                    if date.fromisoformat(fact["valid_until"]) >= new:
                        case = "above"
                r["verdicts_after"][name] = expected(case, r["family"])[0]
        out.append({"release": am["release"], "documents": am.get("documents", {}), "affected": affected,
                    "new_deadline": new.isoformat(), "old_deadline": deadline.isoformat()})
    return out, skipped


def build(dataset: Path) -> dict:
    """Write gold.json and profiles/ from packs/<notice>/{pack.json, requirements.json}. Returns counts."""
    meta = json.loads((dataset / "dataset.json").read_text())
    today = date.fromisoformat(meta["today"])
    notices, counts = [], {"packs": 0, "requirements": 0, "controlled": 0, "not_controllable": 0, "confirmed": 0, "packs_without_requirements": 0}
    out_profiles = dataset / "profiles"
    out_profiles.mkdir(exist_ok=True)
    for old in out_profiles.glob("*.json"):
        old.unlink()
    for pack_dir in sorted((dataset / "packs").iterdir() if (dataset / "packs").is_dir() else []):
        pack = json.loads((pack_dir / "pack.json").read_text())
        req_file = pack_dir / "requirements.json"
        counts["packs"] += 1
        if not req_file.exists():
            counts["packs_without_requirements"] += 1
            continue
        reqs = json.loads(req_file.read_text())
        notice, profiles = build_pack(pack, reqs, today)
        notices.append(notice)
        for p in profiles:
            (out_profiles / f"{p['name']}.json").write_text(json.dumps(p, indent=1) + "\n")
        counts["requirements"] += len(reqs)
        counts["controlled"] += len(notice["requirements"])
        counts["not_controllable"] += len(notice["not_controllable"])
        counts["confirmed"] += sum(r["confirmed"] for r in notice["requirements"])
    gold = {"version": meta.get("version", "synth-1"), "kind": "real-tenders-synthetic-suppliers", "today": meta["today"],
            "note": "REAL tenders, SYNTHETIC suppliers: expected verdicts are known by construction from the case definitions in "
                    "tenderfit/eval/synth.py. Only requirements a person confirmed count toward accuracy.",
            "notices": notices, "counts": counts}
    (dataset / "gold.json").write_text(json.dumps(gold, indent=1) + "\n")
    return counts


def export_requirements(conn, version_id: int) -> list[dict]:
    """The accepted, quote-verified requirements of one notice version, with their conditions, as the generator reads them.
    Rejected proposals live in requirement_rejection and never reach this list."""
    out = []
    for r in conn.execute("""SELECT r.id, r.statement, r.quote, r.category, r.obligation, r.condition, r.equivalent_allowed,
            r.evidence_needed, r.lot_no FROM requirement r WHERE r.version_id = %s ORDER BY r.id""", (version_id,)):
        conds = [{"label": c["label"], "condition": c["condition"], "mandatory": c["mandatory"], "quote": c["quote"]}
                 for c in conn.execute("SELECT * FROM requirement_condition WHERE requirement_id = %s ORDER BY ordinal", (r["id"],))]
        out.append({"id": f"r{r['id']}", "lot": r["lot_no"] or "1", "statement": r["statement"], "quote": r["quote"],
                    "category": r["category"], "obligation": r["obligation"], "condition": r["condition"],
                    "equivalent_allowed": r["equivalent_allowed"], "evidence_needed": list(r["evidence_needed"]),
                    "conditions": conds, "accepted": True, "quote_verified": True, "confirmed_by": None, "confirmed_at": None})
    return out
