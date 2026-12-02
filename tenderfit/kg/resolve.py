"""Entity resolution over the verified graph: link a requirement's words to graph nodes, and propose node merges.

Exact matches come first (standard codes, amounts with units, ISO dates, normalised labels). Embedding similarity is used
only where the spec allows it: to link seeds above 0.8, and to *propose* (never perform) merges of DefinedTerm and
Certificate nodes above 0.9. Every proposal is logged with both names; nothing here writes to the graph."""
import logging
import math
from collections.abc import Iterable
from dataclasses import dataclass

from tenderfit.documents.text import normalise
from tenderfit.extraction.validate import numbers_in

log = logging.getLogger(__name__)
SEED_SIMILARITY = 0.8
MERGE_SIMILARITY = 0.9
MERGEABLE = ("DefinedTerm", "Certificate")


@dataclass(frozen=True)
class GraphNode:
    id: int
    type: str
    attrs: dict

    @property
    def label(self) -> str:
        return str(self.attrs.get("label") or "")


def _cosine(a: list[float], b: list[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / (na * nb) if na and nb else 0.0


def exact_match(node: GraphNode, text: str) -> bool:
    """True when the node's identifying value is stated in the text, by the same normalisation the verifier uses."""
    norm = normalise(text)
    a = node.attrs
    if node.type == "Threshold":
        return a.get("quantity") is not None and float(a["quantity"]) in numbers_in(text) and normalise(str(a.get("unit") or "")) in norm
    if node.type == "Standard":
        return bool(a.get("code")) and normalise(str(a["code"])) in norm
    if node.type == "Deadline":
        return bool(a.get("date")) and str(a["date"]) in text
    label = normalise(node.label)
    return len(label) >= 3 and label in norm


def link_seeds(nodes: Iterable[GraphNode], text: str, emb=None) -> list[int]:
    """Graph nodes the requirement text names. Exact matches first; embedding similarity above 0.8 only when none match.
    Deterministic: ties and order follow node id."""
    nodes = sorted(nodes, key=lambda n: n.id)
    exact = [n.id for n in nodes if exact_match(n, text)]
    if exact or emb is None:
        return exact
    labelled = [n for n in nodes if n.label and n.type not in ("Passage",)]
    if not labelled:
        return []
    vectors = emb.encode([text] + [n.label for n in labelled])
    query = vectors[0]
    return [n.id for n, v in zip(labelled, vectors[1:]) if _cosine(query, v) > SEED_SIMILARITY]


def merge_proposals(nodes: Iterable[GraphNode], emb) -> list[dict]:
    """Pairs of same-type DefinedTerm or Certificate nodes whose labels are near-identical in meaning. Proposed and logged,
    never merged automatically: two terms that read alike in different tenders may mean different things."""
    out = []
    for kind in MERGEABLE:
        group = sorted((n for n in nodes if n.type == kind and n.label), key=lambda n: n.id)
        if len(group) < 2:
            continue
        vectors = emb.encode([n.label for n in group])
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                similarity = _cosine(vectors[i], vectors[j])
                if similarity > MERGE_SIMILARITY and normalise(group[i].label) != normalise(group[j].label):
                    proposal = {"type": kind, "a": group[i].id, "b": group[j].id, "a_label": group[i].label,
                                "b_label": group[j].label, "similarity": round(similarity, 4)}
                    log.info("KG merge proposed: %s", proposal)
                    out.append(proposal)
    return out
