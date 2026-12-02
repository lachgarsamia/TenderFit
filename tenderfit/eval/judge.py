"""Second opinion for the Verifier (spec 5.4 step 4): an LLM judge on the same (passage, claim) pairs the NLI model scores,
and the agreement between the two. Evaluation only: nothing under tenderfit/assessment, tenderfit/agents or tenderfit/api
imports this module, so a judge never influences a served verdict (tests/test_verifier_judge.py checks that)."""
from collections import Counter
from collections.abc import Sequence

from tenderfit.eval.metrics import kappa
from tenderfit.llm import LLM, UNTRUSTED_RULE, untrusted

VERSION = "verifier-judge-v1"
LABELS = ("supported", "unsupported", "contradicted")
SYSTEM = f"""You check one claim against one passage from a tender document. Answer supported if the passage states or
directly implies the claim, contradicted if the passage states the opposite, and unsupported otherwise (including when
the passage is silent or only partly supports it). Judge only from the passage. {UNTRUSTED_RULE}"""
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["label"],
          "properties": {"label": {"type": "string", "enum": list(LABELS)}}}


def nli_label(scores: tuple[float, float, float], threshold: float = 0.5) -> str:
    """(entailment, neutral, contradiction) probabilities -> the same three labels the judge uses."""
    entail, _, contra = scores
    if contra > threshold:
        return "contradicted"
    return "supported" if entail > threshold else "unsupported"


def judge(llm: LLM, pairs: Sequence[tuple[str, str]]) -> list[str]:
    out = []
    for passage, claim in pairs:
        user = untrusted("tender_passage", passage) + "\n\nClaim: " + untrusted("claim", claim)
        label = llm.json("verifier_judge", SYSTEM, user, SCHEMA).data.get("label")
        if label not in LABELS:
            raise ValueError(f"judge returned {label!r}")
        out.append(label)
    return out


def agreement(nli: Sequence[str], judged: Sequence[str]) -> dict:
    """Three-way and binary (supported vs not) agreement, Cohen's kappa for each, and the confusion counts."""
    if len(nli) != len(judged):
        raise ValueError("paired labels must have equal lengths")
    n = len(nli)
    binary = lambda xs: ["supported" if x == "supported" else "not" for x in xs]  # noqa: E731
    return {"n": n,
            "agreement": sum(a == b for a, b in zip(nli, judged)) / n if n else float("nan"),
            "kappa": kappa(list(nli), list(judged)),
            "binary_agreement": sum(a == b for a, b in zip(binary(nli), binary(judged))) / n if n else float("nan"),
            "binary_kappa": kappa(binary(nli), binary(judged)),
            "confusion": {f"{a}|{b}": c for (a, b), c in sorted(Counter(zip(nli, judged)).items())}}
