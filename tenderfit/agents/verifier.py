"""Citation entailment: after guard(), check that the passages a model or agent verdict cites do not contradict its reasoning.

A quote that exists is not a quote that supports. For each (cited passage, claim) pair an NLI cross-encoder gives entailment,
neutral and contradiction probabilities. Contradiction above the threshold on any claim lowers Met to needs confirmation;
no claim entailed by any citation adds an escalation flag. The verifier never raises a verdict."""
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Protocol

from tenderfit.config import settings
from tenderfit.db import Conn
from tenderfit.rules.engine import MET, NEEDS

CONTRADICTED = "a cited passage contradicts the reasoning"
NOT_ENTAILED = "no claim in the reasoning is entailed by a cited passage"


class NLI(Protocol):
    def predict(self, pairs: list[tuple[str, str]]) -> list[tuple[float, float, float]]:
        """(premise, hypothesis) pairs -> (entailment, neutral, contradiction) probabilities."""
        ...


class CrossEncoderNLI:
    def __init__(self, name: str):
        from sentence_transformers import CrossEncoder

        from tenderfit.retrieval.search import _materialise
        self.model = CrossEncoder(name, device="cpu")
        _materialise(self.model.model)
        labels = {v.lower(): int(k) for k, v in self.model.model.config.id2label.items()}
        self.order = (labels["entailment"], labels["neutral"], labels["contradiction"])

    def predict(self, pairs: list[tuple[str, str]]) -> list[tuple[float, float, float]]:
        if not pairs:
            return []
        probs = self.model.predict(pairs, apply_softmax=True)
        return [(float(p[self.order[0]]), float(p[self.order[1]]), float(p[self.order[2]])) for p in probs]


@lru_cache(maxsize=1)
def nli() -> NLI:
    return CrossEncoderNLI(settings.nli_model)


def claims(reason: str) -> list[str]:
    """Claim sentences of a verdict's reason. The guard's own bracketed notes are not claims about the passage."""
    text = re.sub(r"\[[^\]]*\]", " ", reason)
    parts = re.split(r"(?<=[.;!?])\s+|\n+", text)
    return [p.strip() for p in parts if len(p.split()) >= 3][:8]


@dataclass
class Check:
    claims: list[dict] = field(default_factory=list)
    min_entailment: float | None = None
    contradicted: bool = False
    entailed: bool = False


def check(reason: str, passages: list[str], model: NLI, threshold: float | None = None) -> Check:
    threshold = settings.verifier_contradiction if threshold is None else threshold
    found = claims(reason)
    if not found or not passages:
        return Check()
    pairs = [(p, c) for c in found for p in passages]
    scores = model.predict(pairs)
    out = Check()
    for i, c in enumerate(found):
        row = scores[i * len(passages):(i + 1) * len(passages)]
        entail, contra = max(s[0] for s in row), max(s[2] for s in row)
        out.claims.append({"claim": c, "entailment": round(entail, 4), "contradiction": round(contra, 4)})
        out.contradicted |= contra > threshold
        out.entailed |= entail > 0.5
    out.min_entailment = min(c["entailment"] for c in out.claims)
    return out


def apply(d, result: Check):
    """Lower, never raise. Returns the same Decision, changed in place."""
    if result.contradicted:
        d.escalate.append(CONTRADICTED)
        if d.status == MET:
            d.status, d.basis, d.needs_human = NEEDS, None, d.needs_human or "G2"
            d.reason = f"{d.reason} [{CONTRADICTED}]"
    elif result.claims and not result.entailed:
        d.escalate.append(NOT_ENTAILED)
    d.entailment = result.min_entailment
    d.verification = result.claims
    return d


def verify_decision(conn: Conn, d, model: NLI | None = None):
    """Runs on model and agent verdicts that cite a passage; rule verdicts are not reasoning and are left alone."""
    if d.decided_by not in ("model", "agent") or not d.citations:
        return d
    ids = sorted({pid for pid, _ in d.citations})
    texts = [r["text"] for r in conn.execute("SELECT text FROM passage WHERE id = ANY(%s) ORDER BY id", (ids,))]
    return apply(d, check(d.reason, texts, model or nli()))
