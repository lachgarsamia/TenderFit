"""Personalized PageRank over the verified knowledge graph (HippoRAG-style), used as a fourth ranking in RRF (arm B7).

The graph for one assessed version and one supplier holds KG nodes joined by verified edges valid at that version (weight
1.0), and passage nodes joined to every node an edge they evidence names (weight 0.5). It is undirected. Unverified edges,
other versions' edges and other suppliers' passages never enter it, so PPR cannot reach what decide() may not read.

    pi(t+1) = (1 - d) s + d P^T pi(t),   P = row-normalised weights

s puts weight on each seed in proportion to its inverse degree, so generic nodes do not dominate. Iteration stops when the
L1 change is below 1e-6 or after 50 iterations. Everything is deterministic: no sampling, ordered ids."""
from dataclasses import dataclass, field

import numpy as np
from scipy import sparse

from tenderfit.db import Conn
from tenderfit.kg.resolve import GraphNode, link_seeds
from tenderfit.kg.temporal import as_of

EDGE_WEIGHT = 1.0
MENTION_WEIGHT = 0.5
TOLERANCE = 1e-6
MAX_ITERATIONS = 50
TOP = 50


@dataclass
class Graph:
    keys: list[tuple[str, int]]                 # ("node", kg_node.id) or ("passage", passage.id), in matrix order
    weights: sparse.csr_matrix
    nodes: dict[int, GraphNode] = field(default_factory=dict)
    labels: dict[tuple[str, int], str] = field(default_factory=dict)

    @property
    def index(self) -> dict[tuple[str, int], int]:
        return {k: i for i, k in enumerate(self.keys)}


def build(conn: Conn, version: int, profile: int | None) -> Graph:
    """The supplier-visible verified graph valid at this version. Reads only."""
    edges = as_of(conn, version, profile)  # verified only, scoped on edge and both endpoints
    evidence = conn.execute("""SELECT ev.edge_id, ev.passage_id FROM kg_evidence ev JOIN passage p ON p.id = ev.passage_id
        JOIN document d ON d.id = p.document_id WHERE ev.version_id = %s AND d.version_id = %s
        AND (d.owner_profile_id IS NULL OR d.owner_profile_id = %s) ORDER BY ev.edge_id, ev.passage_id""",
                            (version, version, profile)).fetchall()
    by_edge: dict[int, list[int]] = {}
    for row in evidence:
        by_edge.setdefault(row["edge_id"], []).append(row["passage_id"])
    nodes: dict[int, GraphNode] = {}
    pairs: dict[tuple[tuple[str, int], tuple[str, int]], float] = {}

    def link(a: tuple[str, int], b: tuple[str, int], w: float) -> None:
        if a != b:
            key = (min(a, b), max(a, b))
            pairs[key] = max(pairs.get(key, 0.0), w)

    for e in edges:
        if e["status"] != "verified" or e["id"] not in by_edge:
            continue
        nodes[e["from_node"]] = GraphNode(e["from_node"], e["source_type"], e["source"])
        nodes[e["to_node"]] = GraphNode(e["to_node"], e["target_type"], e["target"])
        link(("node", e["from_node"]), ("node", e["to_node"]), EDGE_WEIGHT)
        for pid in by_edge[e["id"]]:
            link(("passage", pid), ("node", e["from_node"]), MENTION_WEIGHT)
            link(("passage", pid), ("node", e["to_node"]), MENTION_WEIGHT)
    keys = sorted({k for pair in pairs for k in pair})
    index = {k: i for i, k in enumerate(keys)}
    rows, cols, vals = [], [], []
    for (a, b), w in sorted(pairs.items()):
        rows += [index[a], index[b]]
        cols += [index[b], index[a]]
        vals += [w, w]
    n = len(keys)
    weights = sparse.csr_matrix((vals, (rows, cols)), shape=(n, n), dtype=np.float64)
    labels = {("node", i): f"{n.type} {n.label}".strip() for i, n in nodes.items()}
    return Graph(keys, weights, nodes, labels)


def personalized_pagerank(weights: sparse.csr_matrix, seeds: dict[int, float], d: float = 0.5,
                          tol: float = TOLERANCE, max_iter: int = MAX_ITERATIONS) -> tuple[np.ndarray, int]:
    """Power iteration. seeds maps matrix index to raw seed weight (normalised here). Returns (scores, iterations).
    Mass at a node with no edges returns to the seeds, so the scores always sum to one."""
    if not 0 < d < 1:
        raise ValueError("damping must be in (0, 1)")
    n = weights.shape[0]
    if n == 0 or not seeds:
        return np.zeros(n), 0
    s = np.zeros(n)
    for i, w in seeds.items():
        s[i] += w
    if s.sum() <= 0:
        return np.zeros(n), 0
    s /= s.sum()
    out_weight = np.asarray(weights.sum(axis=1)).ravel()
    dangling = out_weight == 0
    inv = np.divide(1.0, out_weight, out=np.zeros(n), where=~dangling)
    transition_t = (sparse.diags(inv) @ weights).T.tocsr()  # P^T
    pi = s.copy()
    for it in range(1, max_iter + 1):
        following = (1 - d) * s + d * (transition_t @ pi + pi[dangling].sum() * s)
        change = float(np.abs(following - pi).sum())
        pi = following
        if change < tol:
            return pi, it
    return pi, max_iter


def seed_weights(graph: Graph, seed_nodes: list[int]) -> dict[int, float]:
    """Inverse node degree, as HippoRAG does: a node linked to everything says little about any one passage."""
    index = graph.index
    degree = np.asarray((graph.weights > 0).sum(axis=1)).ravel()
    return {index[("node", n)]: 1.0 / max(1, int(degree[index[("node", n)]])) for n in seed_nodes if ("node", n) in index}


def rank(conn: Conn, version: int, req: dict, profile: int | None, emb=None, d: float | None = None,
         top: int = TOP) -> list[dict]:
    """Passages ranked by PPR from the requirement's seed nodes: [{id, score, rank, why}], best first, zero scores dropped.
    Falls back to the requirement's own passage as the only seed when no node is named."""
    from tenderfit.config import settings
    d = settings.ppr_damping if d is None else d
    graph = build(conn, version, profile)
    if not graph.keys:
        return []
    text = f"{req['statement']}\n{req['quote']}"
    seed_nodes = link_seeds(graph.nodes.values(), text, emb)
    seeds = seed_weights(graph, seed_nodes)
    index = graph.index
    if not seeds and ("passage", req["passage_id"]) in index:
        seeds = {index[("passage", req["passage_id"])]: 1.0}
    scores, _ = personalized_pagerank(graph.weights, seeds, d)
    named = ", ".join(graph.labels[("node", n)] for n in seed_nodes[:3])
    ranked = sorted(((float(scores[i]), key[1]) for i, key in enumerate(graph.keys) if key[0] == "passage" and scores[i] > 0),
                    key=lambda x: (-x[0], x[1]))[:top]
    return [{"id": pid, "score": score, "rank": r,
             "why": f"connected to {named or 'the requirement source'} (graph score rank {r})"}
            for r, (score, pid) in enumerate(ranked, start=1)]
