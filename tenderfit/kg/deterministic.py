"""The deterministic tier of the knowledge graph: every regex passage_edge copied in as a typed edge (spec 2.2, step 4).

REFERENCES stays REFERENCES and DEFINED_BY becomes USES_TERM, both between Passage nodes. A passage node's label is its
location (document, section, paragraph), which is stable across notice versions, so an unchanged link is extended rather
than duplicated when a new version arrives. The quote is the reference wording exactly as it appears in the source passage.
Edges are stored with tier 'deterministic' and evidenced by both the source and the target passage, so graph retrieval can
reach the passage a requirement points to. A link is copied only when both passages share one owner (both public, or both
the same supplier's upload): a public node must never carry the location of a private document."""
import json
import re

from tenderfit.db import Conn
from tenderfit.kg.ontology import Edge, EdgeType, Node
from tenderfit.kg.temporal import document_labels, location_label, publish

KINDS: dict[str, EdgeType] = {"REFERENCES": "REFERENCES", "DEFINED_BY": "USES_TERM"}


def _label(row: dict, prefix: str) -> str:
    return location_label(row[prefix + "doc"], row[prefix + "section"], row[prefix + "ordinal"])


def _quote(label: str, text: str) -> str | None:
    m = re.search(re.escape(label), text, re.I)
    return m.group(0) if m else None


def import_version(conn: Conn, version: int, profile: int | None) -> dict:
    """Copy this version's supplier-visible passage edges. Idempotent per source passage. Caller commits."""
    rows = conn.execute("""SELECT e.kind, e.label, s.id AS s_id, s.text AS s_text, s.section AS s_section, s.ordinal AS s_ordinal,
            t.id AS t_id, t.section AS t_section, t.ordinal AS t_ordinal, sd.owner_profile_id AS owner,
            sd.id AS s_doc_id, td.id AS t_doc_id
        FROM passage_edge e JOIN passage s ON s.id = e.from_passage_id JOIN document sd ON sd.id = s.document_id
        JOIN passage t ON t.id = e.to_passage_id JOIN document td ON td.id = t.document_id
        WHERE e.version_id = %(v)s AND sd.version_id = %(v)s AND td.version_id = %(v)s
          AND sd.owner_profile_id IS NOT DISTINCT FROM td.owner_profile_id
          AND (sd.owner_profile_id IS NULL OR sd.owner_profile_id = %(p)s)
        ORDER BY s.id, e.kind, e.label, t.id""", {"v": version, "p": profile}).fetchall()
    labels = document_labels(conn, version)
    rows = [{**r, "s_doc": labels[r["s_doc_id"]], "t_doc": labels[r["t_doc_id"]]} for r in rows]
    by_source: dict[int, list[dict]] = {}
    for r in rows:
        by_source.setdefault(r["s_id"], []).append(r)
    copied = skipped = 0
    for source, links in by_source.items():
        first = links[0]
        nodes = {"s": Node(id="s", type="Passage", label=_label(first, "s_"))}
        edges, targets = [], {}
        for r in links:
            quote = _quote(r["label"], r["s_text"])
            if quote is None:
                skipped += 1
                continue
            key = f"t{r['t_id']}"
            nodes[key] = Node(id=key, type="Passage", label=_label(r, "t_"))
            targets[nodes[key].identity()] = r["t_id"]
            edge = Edge(type=KINDS[r["kind"]], source="s", target=key, quote=quote)
            if edge not in edges:
                edges.append(edge)
        if not edges:
            continue
        slot = "det:" + json.dumps([first["s_doc"], first["s_section"], first["s_ordinal"]])
        ids = publish(conn, version, source, slot, list(nodes.values()), edges, first["owner"], tier="deterministic")
        for e in conn.execute("""SELECT e.id, n.key FROM kg_edge e JOIN kg_node n ON n.id = e.to_node
                                 WHERE e.id = ANY(%s) AND e.status = 'verified'""", (ids,)):
            if e["key"] in targets:
                conn.execute("INSERT INTO kg_evidence (edge_id, version_id, passage_id) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                             (e["id"], version, targets[e["key"]]))
        copied += len(edges)
    return {"copied": copied, "skipped": skipped}
