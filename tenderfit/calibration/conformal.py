"""Conformal control of false Met. Pure functions; no database, no model.

A verdict is (predicted status, confidence score s, gold status). The unit of exchangeability is the tender pack, because
requirements inside one pack are not independent.

Conformal risk control (CRC), a bound on all verdicts. For pack k and threshold lambda,
    L_k(lambda) = (1 / n_k) * #{i in k : pred_i = met, s_i >= lambda, gold_i != met}
is in [0, 1] and non-increasing in lambda. With K calibration packs and target alpha,
    lambda_hat = inf { lambda : K / (K + 1) * mean_k L_k(lambda) + 1 / (K + 1) <= alpha }.
For a new pack exchangeable with the calibration packs, E[L_new(lambda_hat)] <= alpha.

Learn-then-Test (LTT), a high-probability bound on the error among accepted Met verdicts. For each lambda on a grid, from
the most conservative down, test H0: P(gold != met | pred = met, s >= lambda) > alpha with a binomial tail p-value; fixed-
sequence testing at level delta stops at the first failure. With probability at least 1 - delta, the chosen lambda has
acceptance-conditioned error at most alpha. Its binomial test treats verdicts as independent, which packs are not: report it
as the weaker of the two.

None means "accept no model Met": every Met below a rule's s = 1 becomes needs confirmation, which is itself a finding."""
import math
from collections.abc import Sequence
from dataclasses import dataclass

MET = "met"
Verdict = tuple[str | None, float | None, str]  # (pred, score, gold)


DEFAULT_ALPHA = 0.10  # preregistered target: alpha = 0.05 is infeasible with the 15 planned calibration packs


def min_packs(alpha: float) -> int:
    """The fewest calibration packs K for which 1 / (K + 1) <= alpha."""
    return max(1, math.ceil(1 / alpha - 1 - 1e-12))


class Infeasible(ValueError):
    """No threshold, not even accepting nothing, meets alpha with this many packs: alpha < 1 / (K + 1)."""


@dataclass(frozen=True)
class Threshold:
    method: str
    alpha: float
    lambda_hat: float | None  # None: accept no Met
    packs: int
    delta: float | None = None
    detail: dict | None = None


def _accepted(v: Verdict, lam: float | None) -> bool:
    pred, score, _ = v
    return lam is not None and pred == MET and score is not None and score >= lam


def pack_loss(pack: Sequence[Verdict], lam: float | None) -> float:
    if not pack:
        return 0.0
    return sum(_accepted(v, lam) and v[2] != MET for v in pack) / len(pack)


def grid(packs: Sequence[Sequence[Verdict]]) -> list[float]:
    """Candidate thresholds: every distinct score a Met verdict received, and 0. The risk only changes at these values."""
    return sorted({0.0} | {float(v[1]) for p in packs for v in p if v[0] == MET and v[1] is not None})


def crc(packs: Sequence[Sequence[Verdict]], alpha: float) -> Threshold:
    if not 0 < alpha < 1:
        raise ValueError("alpha must be in (0, 1)")
    k = len(packs)
    if k == 0:
        raise ValueError("calibration needs at least one pack")
    if 1 / (k + 1) > alpha:
        raise Infeasible(f"alpha = {alpha} is infeasible with K = {k} calibration packs: the smallest achievable bound is "
                         f"1/(K+1) = {1 / (k + 1):.4f}; it needs K >= {min_packs(alpha)} (and then only by accepting no model Met)")
    risks = {}
    for lam in grid(packs):  # ascending: the first that satisfies the bound is the infimum
        risk = sum(pack_loss(p, lam) for p in packs) / k
        risks[lam] = risk
        if k / (k + 1) * risk + 1 / (k + 1) <= alpha:
            return Threshold("crc", alpha, lam, k, detail={"empirical_risk": risk})
    return Threshold("crc", alpha, None, k, detail={"empirical_risk": 0.0, "note": "no threshold accepts any Met within alpha"})


def binomial_cdf(k: int, n: int, p: float) -> float:
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(0, k + 1))


def ltt(packs: Sequence[Sequence[Verdict]], alpha: float, delta: float = 0.1) -> Threshold:
    if not 0 < alpha < 1 or not 0 < delta < 1:
        raise ValueError("alpha and delta must be in (0, 1)")
    verdicts = [v for p in packs for v in p]
    chosen, tested = None, []
    for lam in sorted(grid(packs), reverse=True):  # fixed sequence: most conservative first
        accepted = [v for v in verdicts if _accepted(v, lam)]
        errors = sum(v[2] != MET for v in accepted)
        p_value = binomial_cdf(errors, len(accepted), alpha) if accepted else 1.0
        tested.append({"lambda": lam, "accepted": len(accepted), "errors": errors, "p_value": p_value})
        if p_value > delta:
            break
        chosen = lam
    return Threshold("ltt", alpha, chosen, len(packs), delta, {"tests": tested})


def realised(packs: Sequence[Sequence[Verdict]], lam: float | None) -> dict:
    """What a threshold does on held-out packs: mean pack loss, error among accepted Met, and true Met lowered."""
    verdicts = [v for p in packs for v in p]
    accepted = [v for v in verdicts if _accepted(v, lam)]
    true_met = [v for v in verdicts if v[0] == MET and v[2] == MET]
    return {"risk": sum(pack_loss(p, lam) for p in packs) / len(packs) if packs else float("nan"),
            "accepted_error": sum(v[2] != MET for v in accepted) / len(accepted) if accepted else float("nan"),
            "true_met_lowered": sum(not _accepted(v, lam) for v in true_met) / len(true_met) if true_met else float("nan")}


def confidence(decided_by: str, status: str, agreement: float | None, entailment: float | None) -> float | None:
    """The fixed score formula: a rule Met is 1; a model or agent Met is min(agreement, entailment) over what was measured.
    A missing agreement counts as 0 (never assumed). Not Met verdicts carry no score."""
    if status != MET:
        return None
    if decided_by == "rule":
        return 1.0
    parts = [agreement if agreement is not None else 0.0] + ([entailment] if entailment is not None else [])
    return max(0.0, min(1.0, min(parts)))
