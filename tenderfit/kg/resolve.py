"""Entity resolution over the verified graph: link a requirement's words to graph nodes, and propose node merges.

Exact matches come first (standard codes, amounts with units, ISO dates, normalised labels). Embedding similarity is used
only where the spec allows it: to link seeds above 0.8, and to *propose* (never perform) merges of DefinedTerm and
Certificate nodes above 0.9. Every proposal is stored in kg_merge_audit with both names, the score and the reason, and a
person's decision is recorded there; nodes are never rewritten."""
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


def propose_merges(conn, version: int, profile: int | None, emb) -> list[int]:
    """Store a merge proposal for each near-identical DefinedTerm or Certificate pair this supplier can see in the
    procurement's graph. Re-running is idempotent; a pair already decided keeps its decision. Caller commits."""
    rows = conn.execute("""SELECT n.id, n.type, n.attrs, n.owner_profile_id, n.ocid FROM kg_node n
        JOIN notice_version v ON v.id = %s AND v.ocid = n.ocid
        WHERE n.type = ANY(%s) AND (n.owner_profile_id IS NULL OR n.owner_profile_id = %s) ORDER BY n.id""",
                        (version, list(MERGEABLE), profile)).fetchall()
    ids = []
    for owner in sorted({r["owner_profile_id"] for r in rows}, key=lambda o: (o is not None, o or 0)):
        group = [r for r in rows if r["owner_profile_id"] == owner]  # a public node is never merged with a private one
        for p in merge_proposals([GraphNode(r["id"], r["type"], r["attrs"]) for r in group], emb):
            row = conn.execute("""INSERT INTO kg_merge_audit (ocid, node_type, a_node, b_node, a_label, b_label, score, reason, owner_profile_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (a_node, b_node) DO NOTHING RETURNING id""",
                               (group[0]["ocid"], p["type"], p["a"], p["b"], p["a_label"], p["b_label"], p["similarity"],
                                f"embedding similarity {p['similarity']} > {MERGE_SIMILARITY}", owner)).fetchone()
            if row:
                ids.append(row["id"])
    return ids


def decide_merge(conn, audit_id: int, accept: bool, user: str, profile: int | None) -> dict:
    """A person's decision on a merge proposal. Accepting records the decision only: nodes are never rewritten, so every
    edge keeps its original endpoint and the audit trail stays complete. Caller commits."""
    row = conn.execute("""SELECT * FROM kg_merge_audit WHERE id = %s AND (owner_profile_id IS NULL OR owner_profile_id = %s)
                          FOR UPDATE""", (audit_id, profile)).fetchone()
    if not row:
        raise LookupError("merge proposal not found")
    if row["decision"] != "proposed":
        raise ValueError(f"this proposal was already {row['decision']}")
    decision = "accepted" if accept else "rejected"
    conn.execute("UPDATE kg_merge_audit SET decision = %s, decided_by = %s, decided_at = now() WHERE id = %s", (decision, user, audit_id))
    return {"id": audit_id, "decision": decision}
