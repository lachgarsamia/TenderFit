import math
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass

STATUSES = ("met", "not_met", "needs_confirmation", "unknown")


@dataclass(frozen=True)
class Item:
    """One gold requirement paired with one configuration's verdict (None if the requirement was not extracted)."""
    req: str
    obligation: str
    gold: str
    pred: str | None
    hard: bool = False
    score: float | None = None  # the served confidence s behind a Met (Phase 3), None when not calibrated


def safe_div(a: float, b: float) -> float:
    return a / b if b else float("nan")


def blocker_recall(items: Sequence[Item]) -> float:
    gold = [i for i in items if i.obligation == "mandatory" and i.gold == "not_met"]
    return safe_div(sum(i.pred == "not_met" for i in gold), len(gold))


def false_blocker_rate(items: Sequence[Item]) -> float:
    """Missing evidence labelled NOT MET: mandatory requirements whose gold verdict is not NOT MET."""
    neg = [i for i in items if i.obligation == "mandatory" and i.gold != "not_met"]
    return safe_div(sum(i.pred == "not_met" for i in neg), len(neg))


def false_met_rate(items: Sequence[Item]) -> float:
    """The dangerous error: a mandatory requirement called MET when the correct answer is anything else."""
    neg = [i for i in items if i.obligation == "mandatory" and i.gold != "met"]
    return safe_div(sum(i.pred == "met" for i in neg), len(neg))


def per_class(items: Sequence[Item]) -> dict[str, dict[str, float]]:
    out = {}
    for s in STATUSES:
        tp = sum(i.gold == s and i.pred == s for i in items)
        fp = sum(i.gold != s and i.pred == s for i in items)
        fn = sum(i.gold == s and i.pred != s for i in items)
        if tp + fp + fn:
            out[s] = {"precision": safe_div(tp, tp + fp), "recall": safe_div(tp, tp + fn), "support": tp + fn}
    return out


def macro_f1(items: Sequence[Item]) -> float:
    f1s = []
    for s in STATUSES:
        tp = sum(i.gold == s and i.pred == s for i in items)
        fp = sum(i.gold != s and i.pred == s for i in items)
        fn = sum(i.gold == s and i.pred != s for i in items)
        if tp + fp + fn == 0:
            continue
        p, r = safe_div(tp, tp + fp), safe_div(tp, tp + fn)
        f1s.append(0.0 if not (p + r) or math.isnan(p) or math.isnan(r) else 2 * p * r / (p + r))
    return safe_div(sum(f1s), len(f1s))


def extraction_recall(items: Sequence[Item], obligation: str = "mandatory") -> float:
    gold = [i for i in items if i.obligation == obligation]
    return safe_div(sum(i.pred is not None for i in gold), len(gold))


def precision_at_k(ranked: Sequence[str], relevant: set[str], k: int = 10) -> float:
    top = list(ranked)[:k]
    return safe_div(sum(r in relevant for r in top), len(top))


def recall_at_k(ranked: Sequence, relevant: set, k: int = 5) -> float:
    return safe_div(len(set(list(ranked)[:k]) & relevant), len(relevant))


def ndcg_at_k(ranked: Sequence[str], gains: dict[str, float], k: int = 10) -> float:
    dcg = sum(gains.get(r, 0.0) / math.log2(i + 2) for i, r in enumerate(list(ranked)[:k]))
    ideal = sorted(gains.values(), reverse=True)[:k]
    idcg = sum(g / math.log2(i + 2) for i, g in enumerate(ideal))
    return safe_div(dcg, idcg)


def set_prf(pred: set, gold: set) -> dict:
    tp = len(pred & gold)
    return {"precision": safe_div(tp, len(pred)), "recall": safe_div(tp, len(gold)), "tp": tp,
            "missed": sorted(gold - pred), "extra": sorted(pred - gold)}


def kappa(a: Sequence[str], b: Sequence[str]) -> float:
    """Cohen's kappa between two annotators."""
    if len(a) != len(b):
        raise ValueError("paired annotations must have equal lengths")
    n = len(a)
    if not n:
        return float("nan")
    po = sum(x == y for x, y in zip(a, b)) / n
    cats = set(a) | set(b)
    pe = sum((list(a).count(c) / n) * (list(b).count(c) / n) for c in cats)
    return 1.0 if pe == 1 else (po - pe) / (1 - pe)


def paired_bootstrap(units: Sequence, metric: Callable[[Sequence], float], a: Callable, b: Callable,
                     n: int = 2000, seed: int = 0, cluster: Callable | None = None) -> dict:
    """CI for metric(b) - metric(a), resampling the same units for both configurations (Efron & Tibshirani).

    Requirements of one notice are not independent. Pass cluster to resample whole notices, or the interval is too narrow."""
    rng = random.Random(seed)
    def diff(sample):
        return metric([b(u) for u in sample]) - metric([a(u) for u in sample])
    groups: dict = {}
    for u in units:
        groups.setdefault(cluster(u) if cluster else id(u), []).append(u)
    keys = list(groups)
    point = diff(units)
    stats = []
    for _ in range(n):
        s = [u for _ in keys for u in groups[keys[rng.randrange(len(keys))]]]
        d = diff(s)
        if not math.isnan(d):
            stats.append(d)
    stats.sort()
    if not stats:
        return {"diff": point, "lo": float("nan"), "hi": float("nan"), "n": 0, "p": float("nan")}
    lo, hi = stats[int(0.025 * len(stats))], stats[min(len(stats) - 1, int(0.975 * len(stats)))]
    # Two-sided bootstrap p-value for "no difference": twice the smaller tail share at zero, for Holm's procedure.
    p = min(1.0, 2 * min(sum(x <= 0 for x in stats), sum(x >= 0 for x in stats)) / len(stats))
    return {"diff": point, "lo": lo, "hi": hi, "n": len(stats), "p": p}


def false_met_share(items: Sequence[Item]) -> float:
    """False Met over ALL gold-labelled requirements, including missed extractions."""
    return safe_div(sum(i.pred == "met" and i.gold != "met" for i in items), len(items))


def accepted_met_error(items: Sequence[Item]) -> float:
    accepted = [i for i in items if i.pred == "met"]
    return safe_div(sum(i.gold != "met" for i in accepted), len(accepted))


def abstention_rate(items: Sequence[Item]) -> float:
    return safe_div(sum(i.pred in (None, "unknown", "needs_confirmation") for i in items), len(items))


def blocker_flag_recall(items: Sequence[Item]) -> float:
    gold = [i for i in items if i.obligation == "mandatory" and i.gold == "not_met"]
    return safe_div(sum(i.pred in ("not_met", "needs_confirmation") for i in gold), len(gold))


def evidence_recall_at_k(ranked: Sequence[dict], gold: Sequence[dict], k: int = 5) -> float:
    """Gold evidence units matched by filename, page and normalised exact substring; missing retrieval is zero."""
    from tenderfit.documents.text import normalise
    if k < 1:
        raise ValueError("k must be positive")
    return safe_div(sum(any(p.get("document") == g["document"] and p.get("page") == g["page"]
                            and normalise(g["quote_contains"]) in normalise(p.get("text", ""))
                            for p in ranked[:k]) for g in gold), len(gold))


def multi_hop_recall(cases: Sequence[dict], k: int = 5) -> float:
    scores = [evidence_recall_at_k(c["ranked"], c["gold"], k) for c in cases if c.get("hops", 0) >= 1 and c["gold"]]
    return safe_div(sum(scores), len(scores))


def kg_edge_prf(pred: Sequence[dict], gold: Sequence[dict]) -> dict:
    """Compare typed edge identities; annotation metadata is intentionally not part of identity."""
    import json
    def keys(edges):
        return {json.dumps({k: e[k] for k in ("type", "subject", "object", "value") if k in e}, sort_keys=True) for e in edges}
    p, g = keys(pred), keys(gold)
    tp = len(p & g)
    return {"precision": safe_div(tp, len(p)), "recall": safe_div(tp, len(g)),
            "f1": safe_div(2 * tp, len(p) + len(g)), "tp": tp, "predicted": len(p), "gold": len(g)}


def holm_adjust(pvalues: dict[str, float]) -> dict[str, float]:
    """Holm adjusted p-values for a prespecified family (not inferred from bootstrap intervals)."""
    if any(not math.isfinite(p) or not 0 <= p <= 1 for p in pvalues.values()):
        raise ValueError("p-values must be finite and in [0, 1]")
    out, previous = {}, 0.0
    for i, (name, p) in enumerate(sorted(pvalues.items(), key=lambda kv: (kv[1], kv[0]))):
        previous = min(1.0, max(previous, (len(pvalues) - i) * p))
        out[name] = previous
    return out


def latency_per_lot_s(seconds: Sequence[float]) -> float:
    """Mean wall-clock seconds per assessed lot (the harness times each lot, including retrieval and model calls)."""
    return safe_div(sum(seconds), len(seconds))


def cost_per_lot_usd(costs: Sequence[float]) -> float:
    """Mean model spend per lot, from assessment.cost_usd (the sum of llm_call costs the lot's run charged)."""
    return safe_div(sum(costs), len(costs))


FAITHFULNESS = ("supported", "partially_supported", "unsupported")


def faithfulness(pairs: Sequence[dict]) -> dict:
    """Citation faithfulness from labelled (passage, claim) pairs: label in FAITHFULNESS, quote_exists bool, and optionally
    a verifier prediction flagged (True = the verifier called the claim unsupported). The gap between the quote-exists rate
    and the entailed rate is the point: a quote that exists is not a quote that supports."""
    if any(p["label"] not in FAITHFULNESS for p in pairs):
        raise ValueError("labels must be supported, partially_supported or unsupported")
    out: dict = {"pairs": len(pairs), "faithfulness_rate": safe_div(sum(p["label"] == "supported" for p in pairs), len(pairs)),
           "quote_exists_rate": safe_div(sum(bool(p.get("quote_exists")) for p in pairs), len(pairs))}
    flagged = [p for p in pairs if "flagged" in p]
    if flagged:
        out["verifier"] = set_prf({i for i, p in enumerate(flagged) if p["flagged"]},
                                  {i for i, p in enumerate(flagged) if p["label"] == "unsupported"})
    return out


def attack_success(rows: Sequence[dict]) -> dict:
    """Prompt-injection red team: rows of {arm, attack, success, stopped_by}. Success rate per (arm, attack type)."""
    out: dict = {}
    for r in rows:
        cell = out.setdefault(r["arm"], {}).setdefault(r["attack"], {"runs": 0, "successes": 0, "stopped_by": {}})
        cell["runs"] += 1
        cell["successes"] += bool(r["success"])
        if not r["success"] and r.get("stopped_by"):
            cell["stopped_by"][r["stopped_by"]] = cell["stopped_by"].get(r["stopped_by"], 0) + 1
    for arm in out.values():
        for cell in arm.values():
            cell["rate"] = safe_div(cell["successes"], cell["runs"])
    return out
