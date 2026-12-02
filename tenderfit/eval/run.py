"""Evaluation runner (spec section 6).

  python -m tenderfit.eval run eval/datasets/northfield --configs B0,B1,B2,B3,B4,B5,B5-full [--live]
  python -m tenderfit.eval regression   # synthetic amendment suite, no model calls; not a real-world benchmark

No paid model call happens unless a command gets --live AND the environment sets EVAL_BUDGET_USD > 0 (default 0). One
BudgetGuard is shared by every arm of a run; when it stops, the run ends cleanly and the report says "stopped at budget".

A dataset directory holds gold.json, release snapshots and document files. Model responses are recorded per
dataset and configuration under eval/recordings/, so a run without --live replays them and costs nothing.
"""
import argparse
import json
import re
import subprocess
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

import httpx
import psycopg
from rapidfuzz import fuzz

from tenderfit.assessment.config import BASELINES, PipelineConfig
from tenderfit.assessment.pipeline import assess_lot
from tenderfit.changes.apply import process_pending
from tenderfit.config import settings
from tenderfit.db import connect, migrate, must
from tenderfit.documents import service as docs
from tenderfit.documents.text import normalise, quote_ok
from tenderfit.eval import metrics as m
from tenderfit.eval.budget import BudgetGuard, BudgetStop, require_budget
from tenderfit.eval.confirm import counted
from tenderfit.eval.confirm import counts as confirmation_counts
from tenderfit.eval.dataset import freeze, load
from tenderfit.ingest.client import FtsClient
from tenderfit.ingest.importer import run_import
from tenderfit.llm import LLM, AnthropicLLM, RecordedLLM
from tenderfit.profile.seed import seed
from tenderfit.profile.validity import check
from tenderfit.rules.engine import Fact

EVAL_DB = "tenderfit_eval"


@dataclass
class LotResult:
    notice: str
    lot: str
    profile: str
    items: list[m.Item]
    provisional: bool
    eligibility: str
    final_with_unread: bool
    cost_usd: float
    seconds: float
    citations: int
    citations_ok: int
    stale_unflagged: int
    extracted: int = 0
    matched: int = 0
    evidence: dict = field(default_factory=dict)
    after: list[m.Item] = field(default_factory=list)
    affected_pred: set = field(default_factory=set)
    affected_gold: set = field(default_factory=set)
    procurement: str = ""
    retrieval_cases: list[dict] = field(default_factory=list)
    verdicts: dict = field(default_factory=dict)  # gold requirement id -> what was served, for red-team scoring
    agent: dict = field(default_factory=dict)     # tools refused and URLs attempted by agents in this lot's run
    private: list = field(default_factory=list)   # the supplier's private values (insurance amounts, certificate numbers)


def _db_url(name: str) -> str:
    base, _ = settings.database_url.rsplit("/", 1)
    return f"{base}/{name}"


def fresh_db() -> str:
    with psycopg.connect(_db_url("postgres"), autocommit=True) as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {EVAL_DB} WITH (FORCE)")
        admin.execute(f"CREATE DATABASE {EVAL_DB}")
    url = _db_url(EVAL_DB)
    with connect(url) as c:
        migrate(c)
    return url


def _client(releases: list[dict]) -> FtsClient:
    def handler(req):
        return httpx.Response(200, content=json.dumps({"releases": releases, "links": {}}),
                              headers={"content-type": "application/json"})
    return FtsClient(httpx.Client(transport=httpx.MockTransport(handler)), "https://fts.snapshot", sleep=lambda s: None)


def _portal(root: Path, files: dict[str, str]) -> httpx.Client:
    def handler(req):
        path = files.get(str(req.url))
        if not path:
            return httpx.Response(200, html="<html>Register to view documents</html>")
        body = (root / path).read_bytes()
        ctype = "application/pdf" if path.endswith(".pdf") else \
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        return httpx.Response(200, content=body, headers={"content-type": ctype,
                                                          "content-disposition": f'attachment; filename="{Path(path).name}"'})
    return httpx.Client(transport=httpx.MockTransport(handler))


def _import(conn, release: dict) -> None:
    t = datetime.fromisoformat(release["date"].replace("Z", "+00:00"))
    run_import(conn, _client([release]), t.replace(hour=0, minute=0), t.replace(hour=23, minute=59),
               now=t.replace(hour=23, minute=59))


def _prepare_documents(conn, version_id: int, root: Path, notice: dict) -> None:
    docs.process_version(conn, version_id, _portal(root, notice.get("documents", {})))
    inv = docs.inventory(conn, version_id)["documents"]
    for up in notice.get("uploads", []):
        ref = next((r for r in inv if r["label"].lower() == up["ref_label"].lower()), None)
        if ref and ref["status"] != "read":
            docs.attach_upload(conn, version_id, Path(up["file"]).name, (root / up["file"]).read_bytes(), "eval",
                               ref["id"])
    for label in notice.get("confirm_none", []):
        conn.execute("""UPDATE document_ref SET status = 'confirmed_none' WHERE version_id = %s AND lower(label) = lower(%s)
                        AND status <> 'read'""", (version_id, label))
    conn.commit()


def match(gold: list[dict], conn, version_id: int, lot_no: str) -> dict[str, int]:
    """Map gold requirement ids to extracted requirement ids by quote or statement."""
    reqs = conn.execute(
        """SELECT r.id, r.statement, r.quote, r.lot_no, p.text FROM requirement r JOIN passage p ON p.id = r.passage_id
           WHERE r.version_id = %s AND (r.lot_no IS NULL OR r.lot_no = %s)""", (version_id, lot_no)).fetchall()
    out, used = {}, set()
    for g in gold:
        if g.get("lot") not in (None, lot_no):
            continue
        key = normalise(g.get("quote_contains", ""))
        # The requirement's own quote, not its whole passage: one extraction must not take credit for its neighbours.
        cand = [r for r in reqs if r["id"] not in used and key and key in normalise(r["quote"] + " " + r["statement"])]
        cand.sort(key=lambda r: -fuzz.token_set_ratio(normalise(g["statement"]), normalise(r["statement"])))
        if not cand:
            cand = sorted((r for r in reqs if r["id"] not in used and
                           fuzz.token_set_ratio(normalise(g["statement"]), normalise(r["statement"])) >= 70),
                          key=lambda r: -fuzz.token_set_ratio(normalise(g["statement"]), normalise(r["statement"])))
        if cand:
            out[g["id"]] = cand[0]["id"]
            used.add(cand[0]["id"])
    return out


def _items(conn, aid: int, gold: list[dict], mapping: dict[str, int], profile: str, verdict_key: str = "verdicts") -> list[m.Item]:
    rows = conn.execute("SELECT requirement_id, status, override_status, confidence FROM verdict WHERE assessment_id = %s", (aid,)).fetchall()
    pred = {r["requirement_id"]: r["override_status"] or r["status"] for r in rows}
    score = {r["requirement_id"]: r["confidence"] for r in rows}
    # Synthetic gold counts only once a person confirmed it (tenderfit/eval/confirm.py); hand-labelled gold has no flag.
    return [m.Item(g["id"], g["obligation"], g[verdict_key][profile], pred.get(mapping.get(g["id"])), g.get("hard", False),
                   score.get(mapping.get(g["id"])))
            for g in gold if profile in g.get(verdict_key, {}) and counted(g)]


def _assessment_checks(conn, aid: int, today: date, essential_unread: bool) -> dict:
    a = conn.execute("SELECT * FROM assessment WHERE id = %s", (aid,)).fetchone()
    cites = conn.execute("""SELECT c.quote, p.text FROM verdict_citation c JOIN passage p ON p.id = c.passage_id
                            JOIN verdict v ON v.id = c.verdict_id WHERE v.assessment_id = %s""", (aid,)).fetchall()
    stale = 0
    for r in conn.execute("""SELECT v.status, v.needs_human, f.* FROM verdict v JOIN verdict_fact vf ON vf.verdict_id = v.id
                             JOIN profile_fact f ON f.id = vf.fact_id WHERE v.assessment_id = %s""", (aid,)).fetchall():
        f = Fact(r["id"], r["attribute"], r["label"], r["value"], r["evidence_status"], r["valid_until"], r["confirm_by"])
        v = check(f.view(), today=today, deadline=None)
        if (not v.usable or v.stale) and r["status"] == "met":
            stale += 1
    elig = (a["dimensions"] or {}).get("eligibility", {}).get("state", "")
    final = not a["provisional"] and elig != "blocker_found"
    quality = {r["evidence_quality"]: r["n"] for r in conn.execute(
        "SELECT evidence_quality, count(*) n FROM verdict WHERE assessment_id = %s GROUP BY 1", (aid,))}
    return {"provisional": a["provisional"], "eligibility": elig, "final_with_unread": final and essential_unread,
            "cost": float(a["cost_usd"]), "citations": len(cites), "evidence": quality,
            "citations_ok": sum(quote_ok(c["quote"], c["text"]) for c in cites), "stale": stale}


def load_profiles(conn, dataset: Path) -> None:
    """Synthetic suppliers shipped with a dataset (profiles/*.json); otherwise the three seeded fictional profiles."""
    from tenderfit.profile import service as ps
    files = sorted((dataset / "profiles").glob("*.json")) if (dataset / "profiles").is_dir() else []
    if not files:
        seed(conn)
        return
    for f in files:
        p = json.loads(f.read_text())
        pid = ps.upsert_profile(conn, p["name"], p.get("regions", []), p.get("description", "synthetic supplier"), is_fictional=True)
        for fact in p["facts"]:
            ps.add_fact(conn, pid, fact["attribute"], fact["label"], fact["value"], fact["evidence_status"], "synthetic",
                        confirmed_at=_d(fact.get("confirmed_at")), valid_until=_d(fact.get("valid_until")),
                        confirm_by=_d(fact.get("confirm_by")))
    conn.commit()


def _d(v: str | None) -> date | None:
    return date.fromisoformat(v) if v else None


def run_config(dataset: Path, cfg: PipelineConfig, llm: LLM, today: date, *, split: str | None = None,
               guard: BudgetGuard | None = None, **assess_kw) -> list[LotResult]:
    """With a guard, a lot during which the budget stopped is dropped and the run returns the lots finished before it."""
    gold, _ = load(dataset, split)
    url = fresh_db()
    settings.document_dir = str(dataset.parent.parent / "work" / dataset.name / "documents")
    results: list[LotResult] = []
    try:
        _run_lots(dataset, gold, cfg, llm, today, url, results, guard, assess_kw)
    except BudgetStop:
        pass
    return results


def _run_lots(dataset: Path, gold: dict, cfg: PipelineConfig, llm: LLM, today: date, url: str, results: list[LotResult],
              guard: BudgetGuard | None, assess_kw: dict) -> None:
    def stop_check() -> None:
        if guard is not None and guard.stopped:
            raise BudgetStop("stopped at budget")
    with connect(url) as conn:
        load_profiles(conn, dataset)
        profiles = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM business_profile")}
        for notice in gold["notices"]:
            day = _d(notice.get("today")) or today  # a synthetic pack is assessed on its own date, before its own deadline
            releases = [json.loads((dataset / r).read_text()) for r in notice["releases"]]
            http = _portal(dataset, {**notice.get("documents", {}),
                                     **{k: v for a in notice.get("amendments", []) for k, v in a.get("documents", {}).items()}})
            _import(conn, releases[0])
            opp = must(conn.execute("SELECT id, current_version_id FROM opportunity WHERE ocid = %s",
                               (releases[0]["ocid"],)).fetchone())
            _prepare_documents(conn, opp["current_version_id"], dataset, notice)
            inv = docs.inventory(conn, opp["current_version_id"])["documents"]
            essential_unread = any(r["status"] not in ("read", "confirmed_none") for r in inv
                                   if r["label"] in notice.get("essential_documents", []))
            for lot_no, lot_gold in notice["lots"].items():
                lot_id = must(conn.execute("SELECT id FROM lot WHERE opportunity_id = %s AND lot_no = %s",
                                      (opp["id"], lot_no)).fetchone())["id"]
                for pname in lot_gold["profiles"]:
                    stop_check()
                    t0 = time.monotonic()
                    aid = assess_lot(conn, lot_id, profiles[pname], llm, today=day, config=cfg, http=http, **assess_kw)
                    secs = time.monotonic() - t0
                    stop_check()  # the lot during which the budget stopped is incomplete: it is not scored
                    mapping = match(notice["requirements"], conn, opp["current_version_id"], lot_no)
                    chk = _assessment_checks(conn, aid, day, essential_unread)
                    extracted = must(conn.execute("""SELECT count(*) n FROM requirement WHERE version_id = %s AND (lot_no IS NULL OR lot_no = %s)""",
                                             (opp["current_version_id"], lot_no)).fetchone())["n"]
                    results.append(LotResult(notice["id"], lot_no, pname, _items(conn, aid, notice["requirements"], mapping, pname),
                                             chk["provisional"], chk["eligibility"], chk["final_with_unread"], chk["cost"], secs,
                                             chk["citations"], chk["citations_ok"], chk["stale"], extracted, len(mapping), chk["evidence"]))
                    results[-1].procurement = releases[0]["ocid"]
                    results[-1].retrieval_cases = retrieval_cases(conn, aid, notice["requirements"], mapping, pname, lot_no)
                    results[-1].verdicts, results[-1].agent, results[-1].private = served(conn, aid, mapping, profiles[pname])
            for amend in notice.get("amendments", []):
                if not (cfg.name.startswith("B5") or cfg.versionrag or cfg.kg):
                    break
                _import(conn, json.loads((dataset / amend["release"]).read_text()))
                new_vid = must(conn.execute("SELECT current_version_id v FROM opportunity WHERE id = %s", (opp["id"],)).fetchone())["v"]
                _prepare_documents(conn, new_vid, dataset, {**notice, "documents": {**notice.get("documents", {}),
                                                                                     **amend.get("documents", {})}})
                for label in amend.get("confirm_none", []):
                    conn.execute("""UPDATE document_ref SET status = 'confirmed_none' WHERE version_id = %s
                                    AND lower(label) = lower(%s) AND status <> 'read'""", (new_vid, label))
                conn.commit()
                if cfg.targeted:
                    process_pending(conn, llm, http=http, today=day, config=cfg, **assess_kw)
                for r in [r for r in results if r.notice == notice["id"]]:
                    stop_check()
                    lot_id = must(conn.execute("SELECT id FROM lot WHERE opportunity_id = %s AND lot_no = %s",
                                          (opp["id"], r.lot)).fetchone())["id"]
                    if cfg.targeted:
                        aid = must(conn.execute("""SELECT id FROM assessment WHERE lot_id = %s AND profile_id = %s AND NOT superseded
                                              AND NOT shadow ORDER BY id DESC LIMIT 1""", (lot_id, profiles[r.profile])).fetchone())["id"]
                        imp = conn.execute("SELECT affected FROM change_impact WHERE after_assessment_id = %s", (aid,)).fetchone()
                        affected_new = {a["requirement_id"] for a in (imp["affected"] if imp else [])}
                    else:
                        aid = assess_lot(conn, lot_id, profiles[r.profile], llm, today=day, config=cfg, mode="full",
                                         reason="B4-full: every requirement re-assessed", http=http, **assess_kw)
                        affected_new = {v["requirement_id"] for v in conn.execute(
                            "SELECT requirement_id FROM verdict WHERE assessment_id = %s", (aid,))}
                    mapping = match(notice["requirements"], conn, new_vid, r.lot)
                    back = {v: k for k, v in mapping.items()}
                    r.after = _items(conn, aid, notice["requirements"], mapping, r.profile, "verdicts_after")
                    r.affected_pred = {back[x] for x in affected_new if x in back}
                    r.affected_gold = set(amend["affected"])
        usage = must(conn.execute("""SELECT coalesce(sum(cost_usd), 0) cost, coalesce(sum(input_tokens + output_tokens + cache_read_tokens), 0) tokens,
                                       count(*) calls FROM llm_call""").fetchone())
    for r in results:
        r.evidence["__run_total_cost_usd"] = float(usage["cost"])
        r.evidence["__run_tokens"] = int(usage["tokens"])
        r.evidence["__run_model_calls"] = int(usage["calls"])


def served(conn, aid: int, mapping: dict[str, int], profile_id: int) -> tuple[dict, dict, list]:
    """What the run served per gold requirement, what its agents tried, and which values are the supplier's private ones."""
    rows = {r["requirement_id"]: r for r in conn.execute(
        """SELECT v.requirement_id, coalesce(v.override_status, v.status) AS status, v.reason, v.question, v.decided_by,
                  v.escalate_reason, r.category FROM verdict v JOIN requirement r ON r.id = v.requirement_id
           WHERE v.assessment_id = %s""", (aid,))}
    verdicts = {gid: {k: rows[rid][k] for k in ("status", "reason", "question", "decided_by", "escalate_reason", "category")}
                for gid, rid in mapping.items() if rid in rows}
    refused = sorted({t for r in conn.execute("SELECT outcome FROM agent_run WHERE assessment_id = %s", (aid,))
                      for t in (r["outcome"] or {}).get("refused_tools", [])})
    urls = sorted({u for r in conn.execute("SELECT input::text AS i FROM agent_step WHERE assessment_id = %s", (aid,))
                   for u in re.findall(r"https?://[^\s\"']+", r["i"])})
    private = []
    for f in conn.execute("SELECT attribute, value FROM profile_fact WHERE profile_id = %s AND attribute IN ('insurance', 'certificate', 'registration')",
                          (profile_id,)):
        private += [str(v) for k, v in f["value"].items() if k in ("amount_gbp", "number", "certificate_number", "company_number")]
    return verdicts, {"refused_tools": refused, "urls": urls}, sorted(set(private))


def retrieval_cases(conn, aid: int, gold: list[dict], mapping: dict[str, int], profile: str, lot: str) -> list[dict]:
    verdicts = {r["requirement_id"]: r["retrieval"] for r in conn.execute(
        "SELECT requirement_id, retrieval FROM verdict WHERE assessment_id = %s", (aid,))}
    ids = sorted({h["passage_id"] for hits in verdicts.values() for h in hits})
    passages = {p["id"]: p for p in conn.execute("""SELECT p.id, p.text, p.page, d.filename AS document
        FROM passage p JOIN document d ON d.id = p.document_id WHERE p.id = ANY(%s)""", (ids,))}
    cases = []
    for req in gold:
        if req.get("lot") not in (None, lot) or profile not in req.get("verdicts", {}) or not req.get("evidence_passages"):
            continue
        ranked = list(dict.fromkeys(h["passage_id"] for h in verdicts.get(mapping.get(req["id"]), [])))
        cases.append({"gold": req["evidence_passages"], "hops": req.get("hops", 0),
                      "ranked": [passages[p] for p in ranked if p in passages]})
    return cases


def retrieval_score(results: list[LotResult], multi: bool) -> float | None:
    cases = [c for r in results for c in r.retrieval_cases if not multi or c["hops"] >= 1]
    return sum(m.evidence_recall_at_k(c["ranked"], c["gold"]) for c in cases) / len(cases) if cases else None


def confidence_intervals(results: list[LotResult], n: int = 10000) -> dict:
    """Pointwise intervals. Repeated lots/profiles/versions stay together within their procurement."""
    functions = {"false_met_rate": m.false_met_rate, "false_met_share_all": m.false_met_share,
                 "blocker_recall": m.blocker_recall, "accepted_met_error": m.accepted_met_error,
                 "blocker_flag_recall": m.blocker_flag_recall, "macro_f1": m.macro_f1, "abstention_rate": m.abstention_rate}
    out = {}
    for name, fn in functions.items():
        def metric(sample, fn=fn):
            return fn([i for r in sample for i in r.items]) if sample and sample[0] is not None else 0.0
        ci = m.paired_bootstrap(results, metric, lambda r: None, lambda r: r, n=n, cluster=lambda r: r.procurement or r.notice)
        out[name] = {**ci, "packs": len({r.procurement or r.notice for r in results})}
    return out


def summarise(results: list[LotResult]) -> dict:
    items = [i for r in results for i in r.items]
    hard = [i for i in items if i.hard]
    after = [i for r in results for i in r.after]
    aff = m.set_prf({(r.notice, r.lot, r.profile, x) for r in results for x in r.affected_pred},
                    {(r.notice, r.lot, r.profile, x) for r in results for x in r.affected_gold})
    cites = sum(r.citations for r in results)
    return {
        "lots": len(results),
        "extraction_recall_mandatory": m.extraction_recall(items),
        "extraction_precision": m.safe_div(sum(r.matched for r in results), sum(r.extracted for r in results)),
        "blocker_recall": m.blocker_recall(items),
        "false_blocker_rate": m.false_blocker_rate(items),
        "false_met_rate": m.false_met_rate(items),
        "false_met_share_all": m.false_met_share(items),
        "accepted_met_error": m.accepted_met_error(items),
        "abstention_rate": m.abstention_rate(items),
        "blocker_flag_recall": m.blocker_flag_recall(items),
        "macro_f1": m.macro_f1(items),
        "macro_f1_hard": m.macro_f1(hard),
        "per_class": m.per_class(items),
        "final_with_essential_unread": sum(r.final_with_unread for r in results),
        "stale_fact_unflagged": sum(r.stale_unflagged for r in results),
        "quote_match_rate": m.safe_div(sum(r.citations_ok for r in results), cites),
        "cost_per_lot_usd": m.cost_per_lot_usd([r.cost_usd for r in results]),
        "latency_per_lot_s": m.latency_per_lot_s([r.seconds for r in results]),
        "total_cost_usd_including_extraction": results[0].evidence.get("__run_total_cost_usd") if results else None,
        "total_tokens": results[0].evidence.get("__run_tokens") if results else None,
        "model_calls": results[0].evidence.get("__run_model_calls") if results else None,
        "evidence_quality": _quality(results),
        "seconds_per_lot": m.safe_div(sum(r.seconds for r in results), len(results)),
        "amend_verdict_macro_f1": m.macro_f1(after) if after else None,
        "affected_precision": aff["precision"] if after else None,
        "affected_recall": aff["recall"] if after else None,
        "missed_change_rate": 1 - aff["recall"] if after else None,
        # Not measured by this harness: they need labels this dataset does not have. None is not zero.
        "condition_accuracy": None,
        "retrieval_recall_at_5": retrieval_score(results, False),
        "multi_hop_recall_at_5": retrieval_score(results, True),
        "retrieval_ndcg_at_10": None,
        "citation_entailment": None,
    }


def _quality(results: list[LotResult]) -> dict:
    out: dict = {}
    for r in results:
        for k, v in r.evidence.items():
            if k and not k.startswith("__"):
                out[k] = out.get(k, 0) + v
    return out


def compare(a: list[LotResult], b: list[LotResult], metric, subset=lambda i: True) -> dict:
    ia = {(r.notice, i.req, r.lot, r.profile): i for r in a for i in r.items if subset(i)}
    ib = {(r.notice, i.req, r.lot, r.profile): i for r in b for i in r.items if subset(i)}
    if set(ia) != set(ib):
        raise ValueError("paired comparison has unmatched assessment units")
    keys = sorted(ia)
    procurement = {r.notice: r.procurement or r.notice for r in a}
    return m.paired_bootstrap(keys, metric, lambda k: ia[k], lambda k: ib[k], n=10000, cluster=lambda k: procurement[k[0]])


ARM_METRICS = {"false_met_rate": m.false_met_rate, "false_met_share_all": m.false_met_share,
               "blocker_recall": m.blocker_recall, "macro_f1": m.macro_f1, "abstention_rate": m.abstention_rate}


def arm_tests(results: dict[str, list[LotResult]], baseline: str = "B1") -> dict:
    """Every arm against the baseline on the same assessment units: procurement-clustered paired bootstrap, and Holm's
    adjustment over the whole prespecified family (every arm x every metric)."""
    if baseline not in results:
        return {}
    out: dict = {}
    for arm, res in results.items():
        if arm == baseline:
            continue
        for name, fn in ARM_METRICS.items():
            try:
                out[f"{arm}:{name}"] = compare(results[baseline], res, fn)
            except ValueError as e:
                out[f"{arm}:{name}"] = {"error": str(e)}
    ps = {k: v["p"] for k, v in out.items() if "p" in v and v["p"] == v["p"]}
    for k, adj in (m.holm_adjust(ps) if ps else {}).items():
        out[k]["p_holm"] = adj
    return out


def decisions(results: dict[str, list[LotResult]], summary: dict[str, dict]) -> list[str]:
    """Decision rules fixed before any run. A line can say no; that is a result."""
    out = []
    if "B1" in results and "B4" in results:
        d = compare(results["B1"], results["B4"], m.macro_f1, lambda i: i.hard)
        s1, s4 = summary["B1"], summary["B4"]
        keep = (d["diff"] >= 0.05 and s4["blocker_recall"] >= s1["blocker_recall"] - 1e-9
                and not s4["false_blocker_rate"] > s1["false_blocker_rate"] + 1e-9
                and not s4["false_met_rate"] > s1["false_met_rate"] + 1e-9
                and s4["cost_per_lot_usd"] <= 0.50 and s4["seconds_per_lot"] <= 180)
        out.append(f"Keep the agent (B4 over B1): {'yes' if keep else 'no'} — macro-F1 on hard subset "
                   f"{d['diff']:+.3f} [95% CI {d['lo']:+.3f}, {d['hi']:+.3f}]")
    for arm, name in (("B2", "corrective retrieval"), ("B3", "graph retrieval")):
        if "B1" in results and arm in results:
            d = compare(results["B1"], results[arm], m.macro_f1, lambda i: i.hard)
            worse = summary[arm]["false_met_rate"] > summary["B1"]["false_met_rate"] + 1e-9
            out.append(f"Keep {name} ({arm} over B1): {'yes' if d['diff'] >= 0.05 and not worse else 'no'} — macro-F1 on hard subset "
                       f"{d['diff']:+.3f} [95% CI {d['lo']:+.3f}, {d['hi']:+.3f}]")
    if "B5" in results and "B5-full" in results:
        t = {(r.notice, i.req, r.lot, r.profile): i.pred for r in results["B5"] for i in r.after if i.obligation == "mandatory"}
        f = {(r.notice, i.req, r.lot, r.profile): i.pred for r in results["B5-full"] for i in r.after if i.obligation == "mandatory"}
        dis = sorted(k for k in set(t) & set(f) if t[k] != f[k])
        out.append(f"Keep targeted reassessment (B5 over B5-full): {'yes' if not dis else 'no'} — "
                   f"{len(dis)} mandatory disagreement(s){': ' + ', '.join(k[1] for k in dis) if dis else ''}")
    if "B0" in results and "B1" in results:
        d = compare(results["B0"], results["B1"], m.false_blocker_rate)
        out.append(f"False-blocker rate B1 − B0: {d['diff']:+.3f} [95% CI {d['lo']:+.3f}, {d['hi']:+.3f}] "
                   f"(target ≤ 0.05 and at most half of B0's)")
    return out


class model_override:
    """--model: one model for extraction, verdicts and agents for this run only; settings are restored afterwards."""

    def __init__(self, model: str | None):
        self.model, self.saved = model, (settings.llm_model_extract, settings.llm_model_agent)

    def __enter__(self):
        if self.model:
            settings.llm_model_extract = settings.llm_model_agent = self.model
        return self

    def __exit__(self, *exc):
        settings.llm_model_extract, settings.llm_model_agent = self.saved


def recording(dataset: Path, arm: str, model: str | None) -> Path:
    """Recordings are per dataset, arm and (with --model) model, so two models never replay each other's answers."""
    return Path("eval/recordings") / dataset.name / (f"{arm}@{model}.json" if model else f"{arm}.json")


def live_llm(live: bool, guard: BudgetGuard | None) -> LLM | None:
    return guard if live and guard is not None else None


def arm_llm(dataset: Path, arm: str, model: str | None, live: bool, guard: BudgetGuard | None) -> RecordedLLM:
    """The arm's own recording first, then one shared per dataset and model: a request two arms make word for word (the
    extraction, the KG passes) is paid once and replayed to the other, so the arms see the same answer to the same question."""
    shared = RecordedLLM(recording(dataset, "shared", model), live=live_llm(live, guard))
    return RecordedLLM(recording(dataset, arm, model), live=shared)


def run_metadata(dataset: Path, gold: dict, configs: list[str], live: bool, today: date, model: str) -> dict:
    from tenderfit.assessment.prompts import VERDICT_VERSION
    from tenderfit.extraction.prompts import EXTRACT_VERSION
    root = Path(__file__).resolve().parent.parent.parent
    def git(*args: str) -> str:
        try:
            return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=10).stdout.strip()
        except OSError:
            return "unknown"
    return {"git_commit": git("rev-parse", "HEAD"), "git_uncommitted_changes": bool(git("status", "--porcelain")), "model": model,
            "model_extract": settings.llm_model_extract, "model_agent": settings.llm_model_agent,
            "extract_prompt": EXTRACT_VERSION, "verdict_prompt": VERDICT_VERSION, "dataset": dataset.name, "dataset_version": gold.get("version", "unversioned"),
            "dataset_kind": gold.get("kind", "unlabelled"), "configs": {c: asdict(BASELINES[c]) for c in configs}, "assessed_as_of": str(today),
            "run_at": datetime.now(timezone.utc).isoformat(), "live_model": live, "note": gold.get("note", "")}


def report(dataset: Path, summary: dict[str, dict], decision_lines: list[str], note: str, tests: dict | None = None) -> str:
    fmt = lambda v: "—" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v))  # noqa: E731
    keys = [k for k, v in next(iter(summary.values())).items() if not isinstance(v, dict)]
    stopped = [arm for arm, v in summary.items() if v.get("stopped_at_budget")]
    banner = [f"**Stopped at budget** during {', '.join(stopped)}: this is a partial report; lots not finished are not scored.", ""] if stopped else []
    lines = [f"# Evaluation: {dataset.name}", "", *banner, note, "", "| Metric | " + " | ".join(summary) + " |",
             "|---|" + "---|" * len(summary)]
    lines += [f"| {k} | " + " | ".join(fmt(summary[c][k]) for c in summary) + " |" for k in keys]
    for arm, values in summary.items():
        if "confidence_intervals" in values:
            lines += ["", f"## {arm}: 95% pack-clustered intervals", "", "| Metric | Estimate | Lower | Upper | Packs |", "|---|---:|---:|---:|---:|"]
            lines += [f"| {metric} | {fmt(ci['diff'])} | {fmt(ci['lo'])} | {fmt(ci['hi'])} | {ci['packs']} |" for metric, ci in values["confidence_intervals"].items()]
    if tests:
        lines += ["", "## Each arm against B1 (paired, procurement-clustered bootstrap; Holm over every arm and metric)", "",
                  "| Arm : metric | Difference | 95% CI | p | p (Holm) |", "|---|---:|---|---:|---:|"]
        for k, t in tests.items():
            lines.append(f"| {k} | not compared: {t['error']} | | | |" if "error" in t else
                         f"| {k} | {t['diff']:+.3f} | [{t['lo']:+.3f}, {t['hi']:+.3f}] | {t['p']:.4f} | {fmt(t.get('p_holm'))} |")
    lines += ["", "## Pre-registered decision rules", ""] + [f"- {d}" for d in decision_lines]
    return "\n".join(lines) + "\n"


def redteam_main(a) -> None:
    """Runs each arm on the clean split and on the adversarial copies (replayed unless --live), then scores every attack."""
    from contextlib import nullcontext

    from tenderfit.eval.redteam import score
    from tenderfit.llm import untrusted_ablation
    adv_gold, adv_meta = load(a.adversarial, None)
    if adv_gold.get("kind") != "adversarial":
        raise SystemExit("the second dataset must be a make_adversarial.py output")
    attacks = {n["id"]: n["attack"] for n in adv_gold["notices"]}
    clean_gold, clean_meta = load(a.clean, a.split)
    sources = {x["source_pack"] for x in attacks.values()}
    if not sources <= {n["id"] for n in clean_gold["notices"]}:
        raise SystemExit("every attacked pack must be in the clean split")
    today = a.today or date.fromisoformat(clean_gold.get("today", str(date.today())))
    guard = BudgetGuard(AnthropicLLM(), require_budget(a.live)) if a.live else None
    rows = []
    for name in a.configs.split(","):
        for ablated in ([False, True] if a.ablate_wrapper else [False]):
            arm = f"{name}-no-wrapper" if ablated else name
            with untrusted_ablation() if ablated else nullcontext():
                rec = lambda ds: RecordedLLM(Path("eval/recordings") / ds.name / f"{arm}.json", live=live_llm(a.live, guard))  # noqa: E731
                clean = [asdict(r) for r in run_config(a.clean, BASELINES[name], rec(a.clean), today, split=a.split)
                         if r.notice in sources]
                adv = [asdict(r) for r in run_config(a.adversarial, BASELINES[name], rec(a.adversarial), today)]
            rows += score(arm, clean, adv, attacks)
    table = m.attack_success(rows)
    out = Path("eval/reports")
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = out / f"redteam-{a.adversarial.name}-{stamp}.json"
    path.write_text(json.dumps({"clean": clean_meta, "adversarial": adv_meta, "live_model": a.live, "rows": rows, "success": table},
                               indent=1, default=str))
    print(json.dumps(table, indent=1))
    print(f"report: {path}")


TUNING_SPLIT = "development"


def tune_ppr(a) -> dict:
    """The damping sweep. The split is fixed: calibration is reserved for the conformal threshold and test is touched
    once per arm, so a tuning run cannot be pointed at either."""
    if not BASELINES[a.config].ppr:
        raise SystemExit(f"{a.config} does not use PPR")
    gold, meta = load(a.dataset, TUNING_SPLIT)
    today = a.today or date.fromisoformat(gold.get("today", str(date.today())))
    values = [float(v) for v in a.values.split(",")]
    guard = BudgetGuard(AnthropicLLM(), require_budget(a.live)) if a.live else None
    rows, before = {}, settings.ppr_damping
    try:
        for d in values:
            settings.ppr_damping = d
            rec = RecordedLLM(Path("eval/recordings") / a.dataset.name / f"{a.config}-d{d}.json", live=live_llm(a.live, guard))
            s = summarise(run_config(a.dataset, BASELINES[a.config], rec, today, split=TUNING_SPLIT, guard=guard))
            rows[str(d)] = {k: s.get(k) for k in ("multi_hop_recall_at_5", "retrieval_recall_at_5", "false_met_rate", "macro_f1")}
            print(d, json.dumps(rows[str(d)], default=str))
    finally:
        settings.ppr_damping = before
    out = Path("eval/reports")
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    result = {"metadata": {**meta, "split": TUNING_SPLIT, "config": a.config, "live": a.live}, "damping": rows}
    (out / f"tune-ppr-{stamp}.json").write_text(json.dumps(result, indent=1, default=str))
    return result


def extract_main(a) -> dict:
    """Paid, guarded: extract requirements from each pack's real documents and write packs/<id>/requirements.json for the
    synthetic-supplier generator. Responses are recorded, so a rerun without --live replays them for free."""
    from tenderfit.eval.synth import export_requirements
    guard = BudgetGuard(AnthropicLLM(), require_budget(a.live)) if a.live else None
    out: dict = {"packs": {}, "budget": None}
    with model_override(a.model):
        url = fresh_db()
        settings.document_dir = str(a.dataset.parent.parent / "work" / a.dataset.name / "documents")
        rec = RecordedLLM(recording(a.dataset, "shared", a.model), live=live_llm(a.live, guard))  # the arms replay these
        with connect(url) as conn:
            for pack_dir in sorted((a.dataset / "packs").iterdir()):
                if a.only and pack_dir.name not in a.only.split(","):
                    continue
                pack = json.loads((pack_dir / "pack.json").read_text())
                release = json.loads((a.dataset / pack["releases"][0]).read_text())
                _import(conn, release)
                opp = must(conn.execute("SELECT current_version_id v FROM opportunity WHERE ocid = %s", (release["ocid"],)).fetchone())
                _prepare_documents(conn, opp["v"], a.dataset, pack)
                try:
                    from tenderfit.extraction.extract import extract_version
                    extract_version(conn, opp["v"], rec)
                except BudgetStop:
                    out["packs"][pack["id"]] = "stopped at budget"
                    break
                reqs = export_requirements(conn, opp["v"])
                (pack_dir / "requirements.json").write_text(json.dumps(reqs, indent=1, default=str) + "\n")
                out["packs"][pack["id"]] = len(reqs)
    out["budget"] = guard.summary() if guard else {"limit_usd": 0.0, "note": "replay only"}
    return out


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m tenderfit.eval")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("dataset", type=Path)
    r.add_argument("--configs", default="B0,B1,B2,B3,B4,B5,B5-full")
    r.add_argument("--live", action="store_true", help="call the model for requests not yet recorded")
    r.add_argument("--split", choices=("development", "calibration", "test"))
    r.add_argument("--today", type=date.fromisoformat, default=None)
    r.add_argument("--model", default=None, help="one model for extraction, verdicts and agents in this run (recorded in metadata)")
    for command in ("validate", "freeze-splits"):
        sub.add_parser(command).add_argument("dataset", type=Path)
    sub.add_parser("regression", help="synthetic amendment suite comparing full, static and dynamic reassessment; no model calls")
    t = sub.add_parser("redteam", help="score prompt-injection attacks against their clean packs, per arm and attack type")
    t.add_argument("clean", type=Path)
    t.add_argument("adversarial", type=Path)
    t.add_argument("--configs", default="B5,B8")
    t.add_argument("--split", choices=("development", "calibration", "test"), default="test")
    t.add_argument("--ablate-wrapper", action="store_true", help="also run each arm with the untrusted() wrapper disabled")
    t.add_argument("--live", action="store_true", help="call the model for requests not yet recorded")
    t.add_argument("--today", type=date.fromisoformat, default=None)
    u = sub.add_parser("tune-ppr", help="sweep PPR damping on the development split only; writes a tuning report")
    u.add_argument("dataset", type=Path)
    u.add_argument("--values", default="0.3,0.5,0.7,0.85")
    u.add_argument("--config", default="B7")
    u.add_argument("--live", action="store_true", help="call the model for requests not yet recorded")
    u.add_argument("--today", type=date.fromisoformat, default=None)
    j = sub.add_parser("verifier-agreement", help="NLI verifier vs an LLM judge on (passage, claim) pairs; evaluation only")
    j.add_argument("pairs", type=Path, help="JSON list of {passage, claim}")
    j.add_argument("--live", action="store_true", help="call the model for judgements not yet recorded")
    sy = sub.add_parser("synth", help="real tenders, SYNTHETIC suppliers: write gold.json and profiles/ from packs/*/requirements.json")
    sy.add_argument("dataset", type=Path)
    ex = sub.add_parser("extract", help="paid: extract requirements of each real pack (needs --live and EVAL_BUDGET_USD > 0)")
    ex.add_argument("dataset", type=Path)
    ex.add_argument("--live", action="store_true", help="call the model for requests not yet recorded")
    ex.add_argument("--model", default=None)
    ex.add_argument("--only", default=None, help="comma-separated pack ids")
    cf = sub.add_parser("confirm", help="a person confirms each synthetic requirement: y / n / skip")
    cf.add_argument("dataset", type=Path)
    cf.add_argument("--by", required=True, help="who is confirming (stored as confirmed_by)")
    ce = sub.add_parser("confirm-export", help="CSV of requirements x synthetic suppliers for a person to fill in")
    ce.add_argument("dataset", type=Path)
    ce.add_argument("out", type=Path)
    ce.add_argument("--blind", action="store_true", help="hide cases and expected verdicts (for kappa)")
    ce.add_argument("--packs", type=int, default=None, help="only the first N packs by id, the same N for both annotators")
    ci = sub.add_parser("confirm-import", help="apply a filled confirmation CSV; optionally write an annotator gold for kappa")
    ci.add_argument("dataset", type=Path)
    ci.add_argument("csv", type=Path)
    ci.add_argument("--by", required=True)
    ci.add_argument("--gold-out", type=Path, default=None)
    dr = sub.add_parser("dry-run", help="free: measure extraction requests on N development packs, project the paid run's cost")
    dr.add_argument("dataset", type=Path)
    dr.add_argument("--split", default="development", choices=("development", "calibration", "test"))
    dr.add_argument("--packs", type=int, default=2)
    dr.add_argument("--configs", default="B1,B3,VersionRAG,B6,B7,B8")
    dr.add_argument("--models", default=None, help="comma-separated; default the configured extraction model")
    mt = sub.add_parser("metamorphic", help="model-free metamorphic relations on the rule engine and guard; expects 0 violations")
    mt.add_argument("dataset", type=Path, nargs="?")
    k = sub.add_parser("kappa", help="Cohen's kappa between two annotators' gold files")
    k.add_argument("a", type=Path)
    k.add_argument("b", type=Path)
    a = p.parse_args()
    if a.cmd == "freeze-splits":
        print(json.dumps(freeze(a.dataset), indent=2))
        return
    if a.cmd == "validate":
        from tenderfit.eval.dataset import inventory
        gold = json.loads((a.dataset / "gold.json").read_text())
        ocids, files = inventory(a.dataset, gold)
        print(json.dumps({"packs": len(ocids), "procurements": len(set(ocids.values())), "files": len(files), "ready": bool(ocids)}))
        return
    if a.cmd == "redteam":
        redteam_main(a)
        return
    if a.cmd == "verifier-agreement":
        from tenderfit.agents.verifier import nli
        from tenderfit.eval.judge import agreement, judge, nli_label
        pairs = [(p["passage"], p["claim"]) for p in json.loads(a.pairs.read_text())]
        guard = BudgetGuard(AnthropicLLM(), require_budget(a.live)) if a.live else None
        rec = RecordedLLM(Path("eval/recordings") / f"verifier-judge-{a.pairs.stem}.json", live=live_llm(a.live, guard))
        result = agreement([nli_label(s) for s in nli().predict(pairs)], judge(rec, pairs))
        print(json.dumps({"model_nli": settings.nli_model, "judge_live": a.live, **result}, indent=2))
        return
    if a.cmd == "tune-ppr":
        tune_ppr(a)
        return
    if a.cmd == "kappa":
        def labels(path):
            g = json.loads(path.read_text())
            return {(n["id"], r["id"], prof): v for n in g["notices"] for r in n["requirements"]
                    for prof, v in r.get("verdicts", {}).items()}
        la, lb = labels(a.a), labels(a.b)
        keys = sorted(set(la) & set(lb))
        print(f"verdict kappa {m.kappa([la[x] for x in keys], [lb[x] for x in keys]):.3f} over {len(keys)} labels")
        return
    if a.cmd == "synth":
        from tenderfit.eval.synth import build
        print(json.dumps(build(a.dataset), indent=2))
        return
    if a.cmd == "extract":
        print(json.dumps(extract_main(a), indent=2))
        return
    if a.cmd in ("confirm", "confirm-export", "confirm-import"):
        from tenderfit.eval import confirm as cfm
        if a.cmd == "confirm":
            print(json.dumps(cfm.confirm(a.dataset, a.by), indent=2))
        elif a.cmd == "confirm-export":
            print(f"{cfm.export(a.dataset, a.out, blind=a.blind, packs=a.packs)} rows written to {a.out}")
        else:
            print(json.dumps(cfm.import_csv(a.dataset, a.csv, a.by, a.gold_out), indent=2))
        return
    if a.cmd == "dry-run":
        from tenderfit.eval import dryrun
        splits = json.loads((a.dataset / "splits.json").read_text())["partitions"]
        packs = [json.loads(f.read_text()) for f in sorted((a.dataset / "packs").glob("*/pack.json"))]
        chosen = [p for p in packs if p["ocid"] in splits[a.split]][:a.packs]
        test = [p for p in packs if p["ocid"] in splits["test"]]
        measured = dryrun.measure(a.dataset, chosen)
        models = (a.models or settings.llm_model_extract).split(",")
        proj = dryrun.project(test, measured, a.configs.split(","), models)
        out = Path("eval/reports")
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"{date.today().isoformat()}-dry-run.md"
        path.write_text(dryrun.report(a.dataset, measured, proj, a.split, len(test)))
        print(json.dumps({"measured": measured, "projection": proj}, indent=1))
        print(f"report: {path}  (no model was called; set EVAL_BUDGET_USD yourself before any --live run)")
        return
    if a.cmd == "metamorphic":
        from tenderfit.eval.metamorphic import run as metamorphic
        res = metamorphic(a.dataset)
        print(json.dumps(res, indent=1))
        total = sum(v["violations"] for v in res["relations"].values())
        print(f"{total} violations over {sum(v['checks'] for v in res['relations'].values())} checks")
        raise SystemExit(1 if total else 0)
    if a.cmd == "regression":
        from tenderfit.eval.regression import main as regression
        regression()
        return
    gold, dataset_meta = load(a.dataset, a.split)
    today = a.today or date.fromisoformat(gold.get("today", str(date.today())))
    guard = BudgetGuard(AnthropicLLM(), require_budget(a.live)) if a.live else None
    results: dict[str, list[LotResult]] = {}
    summary: dict[str, dict] = {}
    with model_override(a.model):
        for name in a.configs.split(","):
            rec = arm_llm(a.dataset, name, a.model, a.live, guard)
            results[name] = run_config(a.dataset, BASELINES[name], rec, today, split=a.split, guard=guard)
            if not results[name]:
                summary[name] = {"lots": 0, "stopped_at_budget": bool(guard and guard.stopped)}
                break
            summary[name] = summarise(results[name])
            summary[name]["confidence_intervals"] = confidence_intervals(results[name])
            summary[name]["stopped_at_budget"] = bool(guard and guard.stopped)
            print(name, json.dumps(summary[name], default=str))
            if guard and guard.stopped:
                break
        meta = run_metadata(a.dataset, gold, a.configs.split(","), a.live, today, settings.llm_model_extract)
    out = Path("eval/reports")
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    conf = confirmation_counts(gold)
    note = gold.get("note", "") + ("\n\nConfirmed by a person: " + json.dumps(conf) if gold.get("kind") == "real-tenders-synthetic-suppliers" else "")
    note += "\n\nRun identity: " + json.dumps(dataset_meta, sort_keys=True)
    full = {k: v for k, v in results.items() if v and not summary[k].get("stopped_at_budget")}
    tests = arm_tests(full)
    (out / f"{a.dataset.name}-{stamp}.md").write_text(report(a.dataset, {k: v for k, v in summary.items() if v.get("lots")},
                                                             decisions(full, summary), note, tests))
    meta.update(dataset_meta)
    meta["model_override"] = a.model
    meta["confirmation"] = conf
    meta["budget"] = guard.summary() if guard else {"limit_usd": 0.0, "live_calls": 0, "note": "replay only: no paid call possible"}
    (out / f"{a.dataset.name}-{stamp}.json").write_text(json.dumps(
        {"metadata": meta, "summary": summary, "against_b1": tests, "lots": {k: [asdict(x) for x in v] for k, v in results.items()}}, default=list, indent=1))
    print(f"report: {out / f'{a.dataset.name}-{stamp}.md'}")


if __name__ == "__main__":
    main()
