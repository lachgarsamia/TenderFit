"""Human confirmation of the synthetic gold. REAL tenders, SYNTHETIC suppliers.

A requirement counts toward accuracy only after a person confirms it: that it is a real requirement of the notice, that
the quote is the buyer's wording, that the condition reads it correctly, and that each synthetic fact really puts it in
the case recorded. Nothing is confirmed by a model or by this code.

    python -m tenderfit.eval confirm <dataset> --by NAME                     # y / n / skip, one requirement at a time
    python -m tenderfit.eval confirm-export <dataset> out.csv [--blind] [--packs N]
    python -m tenderfit.eval confirm-import <dataset> filled.csv --by NAME [--gold-out annotator.json]

Two people label the same packs blind (--blind hides the expected verdicts and cases), import each CSV to an annotator
gold file, and compare them with `python -m tenderfit.eval kappa a.json b.json`.
"""
import csv
import json
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

VERDICTS = ("Met", "Not met", "Needs confirmation", "Unknown")


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def counts(gold: dict) -> dict:
    """How much of the gold a person has looked at. Gold without a `confirmed` field (hand-labelled data) counts as confirmed."""
    reqs = [r for n in gold["notices"] for r in n["requirements"]]
    out = {"requirements": len(reqs), "confirmed": sum(1 for r in reqs if r.get("confirmed", True) is True),
           "rejected": sum(1 for r in reqs if r.get("rejected_by")),
           "not_controllable": sum(len(n.get("not_controllable", [])) for n in gold["notices"])}
    out["pending"] = out["requirements"] - out["confirmed"] - out["rejected"]
    return out


def counted(requirement: dict) -> bool:
    """Only confirmed requirements are scored; unconfirmed synthetic ones are skipped, never guessed."""
    return requirement.get("confirmed", True) is True


def _describe(n: dict, r: dict) -> str:
    lines = [f"\n{n['id']}  {r['id']}  lot {r['lot']}  [{r.get('family')}]", f"  statement: {r['statement']}",
             f"  quote starts: \"{r['quote_contains']}\"", f"  condition: {json.dumps(r.get('condition'))}"]
    for prof, s in r.get("synthetic", {}).items():
        lines.append(f"  {prof}: case {s['case']}, fact {s['fact']!r} -> expected {r['verdicts'][prof]} ({s['why']})")
    return "\n".join(lines)


def confirm(dataset: Path, by: str, ask: Callable[[str], str] = input, say: Callable[[str], None] = print) -> dict:
    """Walk the pending requirements; the gold file is saved after every answer, so quitting keeps the progress."""
    path = dataset / "gold.json"
    gold = json.loads(path.read_text())
    for n in gold["notices"]:
        for r in n["requirements"]:
            if r.get("confirmed") or r.get("rejected_by"):
                continue
            say(_describe(n, r))
            ans = ask("  confirm? [y]es / [n]o / [s]kip / [q]uit: ").strip().lower()
            if ans.startswith("q"):
                return counts(gold)
            if ans.startswith("y"):
                r.update(confirmed=True, confirmed_by=by, confirmed_at=_now())
            elif ans.startswith("n"):
                r.update(confirmed=False, rejected_by=by, rejected_at=_now(),
                         rejected_reason=ask("  what is wrong (one line): ").strip())
            else:
                continue
            path.write_text(json.dumps(gold, indent=1) + "\n")
    return counts(gold)


FIELDS = ["notice", "requirement", "lot", "profile", "statement", "quote_starts", "condition", "supplier_fact", "case",
          "expected_verdict", "your_verdict", "confirm_y_n", "comment"]


def shared_packs(gold: dict, k: int) -> list[str]:
    """The k packs both annotators label for kappa: the first k notice ids in sorted order, fixed in advance."""
    return sorted(n["id"] for n in gold["notices"])[:k]


def export(dataset: Path, out: Path, *, blind: bool = False, packs: int | None = None) -> int:
    """One row per requirement and synthetic supplier. Blind rows hide the case and the expected verdict."""
    gold = json.loads((dataset / "gold.json").read_text())
    keep = set(shared_packs(gold, packs)) if packs else None
    rows = 0
    with out.open("w", newline="") as fh:
        w = csv.DictWriter(fh, FIELDS)
        w.writeheader()
        for n in gold["notices"]:
            if keep is not None and n["id"] not in keep:
                continue
            for r in n["requirements"]:
                for prof, s in r.get("synthetic", {}).items():
                    w.writerow({"notice": n["id"], "requirement": r["id"], "lot": r["lot"], "profile": prof,
                                "statement": r["statement"], "quote_starts": r["quote_contains"],
                                "condition": json.dumps(r.get("condition")), "supplier_fact": s["fact"] or "(none)",
                                "case": "" if blind else s["case"], "expected_verdict": "" if blind else r["verdicts"][prof],
                                "your_verdict": "", "confirm_y_n": "", "comment": ""})
                    rows += 1
    return rows


def import_csv(dataset: Path, filled: Path, by: str, gold_out: Path | None = None) -> dict:
    """Apply a filled CSV. confirm_y_n marks a requirement confirmed when every row of it says y, rejected when any says n.
    your_verdict, where given, goes to an annotator gold file for kappa; it never changes the constructed verdicts."""
    path = dataset / "gold.json"
    gold = json.loads(path.read_text())
    rows = list(csv.DictReader(filled.open()))
    bad = sorted({r["your_verdict"] for r in rows if r["your_verdict"].strip() and r["your_verdict"].strip() not in VERDICTS})
    if bad:
        raise SystemExit(f"unknown verdicts in {filled}: {bad}; use one of {VERDICTS}")
    by_req: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        by_req.setdefault((row["notice"], row["requirement"]), []).append(row)
    applied = 0
    annot = {"version": gold.get("version"), "kind": "annotator", "annotator": by, "notices": []}
    for n in gold["notices"]:
        reqs = []
        for r in n["requirements"]:
            got = by_req.get((n["id"], r["id"]))
            if not got:
                continue
            marks = {g["confirm_y_n"].strip().lower()[:1] for g in got}
            if "n" in marks:
                r.update(confirmed=False, rejected_by=by, rejected_at=_now(),
                         rejected_reason="; ".join(g["comment"] for g in got if g["comment"].strip()))
                applied += 1
            elif marks == {"y"}:
                r.update(confirmed=True, confirmed_by=by, confirmed_at=_now())
                applied += 1
            labels = {g["profile"]: g["your_verdict"].strip() for g in got if g["your_verdict"].strip()}
            if labels:
                reqs.append({"id": r["id"], "lot": r["lot"], "verdicts": labels})
        if reqs:
            annot["notices"].append({"id": n["id"], "requirements": reqs})
    path.write_text(json.dumps(gold, indent=1) + "\n")
    if gold_out:
        gold_out.write_text(json.dumps(annot, indent=1) + "\n")
    return {"rows": len(rows), "requirements_updated": applied, **counts(gold)}
