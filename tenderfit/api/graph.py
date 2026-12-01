"""Read-only graph of recorded dependencies for one supplier's current assessment."""
from fastapi import APIRouter, Depends

from tenderfit.api.assessments import _current_assessment, _lot
from tenderfit.api.deps import current_profile
from tenderfit.db import connect

router = APIRouter()
REQUIREMENT_LIMIT = 100
DEPENDENCY_LIMIT = 2000


@router.get("/lots/{lot_id}/graph")
def dependency_graph(lot_id: int, profile_id: int = Depends(current_profile)):
    with connect() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        lot = _lot(conn, lot_id)
        assessment = _current_assessment(conn, lot_id, profile_id)
        out: dict = {"lot_id": lot_id, "assessment_id": None, "version_id": None,
               "on_current_version": True, "nodes": [], "edges": [], "truncated": False}
        if not assessment:
            return out
        aid, version = assessment["id"], assessment["version_id"]
        out.update(assessment_id=aid, version_id=version, on_current_version=version == lot["current_version_id"])
        rows = conn.execute("""SELECT v.id AS verdict_id, r.id, r.statement, r.passage_id, v.status, v.reason
            FROM verdict v JOIN requirement r ON r.id = v.requirement_id
            LEFT JOIN passage p ON p.id = r.passage_id LEFT JOIN document d ON d.id = p.document_id
            WHERE v.assessment_id = %s AND (d.owner_profile_id IS NULL OR d.owner_profile_id = %s)
            ORDER BY r.id LIMIT %s""", (aid, profile_id, REQUIREMENT_LIMIT + 1)).fetchall()
        out["truncated"] = len(rows) > REQUIREMENT_LIMIT
        rows = rows[:REQUIREMENT_LIMIT]
        nodes: dict[str, dict] = {}
        edges: set[tuple[str, str, str]] = set()

        def node(key, kind, label, detail="", **extra):
            nodes[key] = {"id": key, "kind": kind, "label": label, "detail": detail, **extra}

        def edge(source, target, label):
            if source in nodes and target in nodes:
                edges.add((source, target, label))

        node(f"lot:{lot_id}", "lot", f"Lot {lot['lot_no']}", lot["title"] or lot["opportunity_title"])
        for r in rows:
            node(f"requirement:{r['id']}", "requirement", r["statement"], r["reason"], status=r["status"])
            edge(f"lot:{lot_id}", f"requirement:{r['id']}", "includes")
        ids = [r["id"] for r in rows]
        deps = conn.execute("""SELECT DISTINCT dep.requirement_id, dep.target_type, dep.target_id, dep.kind
            FROM dependency dep LEFT JOIN verdict v ON v.id = dep.verdict_id
            WHERE dep.requirement_id = ANY(%s) AND dep.version_id = %s
              AND (dep.verdict_id IS NULL OR v.assessment_id = %s)
            ORDER BY dep.requirement_id, dep.target_type, dep.target_id, dep.kind LIMIT %s""",
                            (ids, version, aid, DEPENDENCY_LIMIT + 1)).fetchall()
        out["truncated"] |= len(deps) > DEPENDENCY_LIMIT
        deps = deps[:DEPENDENCY_LIMIT]
        # Include the requirement's source even when no separate dependency row was recorded.
        deps += [{"requirement_id": r["id"], "target_type": "passage", "target_id": str(r["passage_id"]), "kind": "source"}
                 for r in rows if r["passage_id"]]
        targets = {kind: [int(d["target_id"]) for d in deps if d["target_type"] == kind and d["target_id"].isdigit()]
                   for kind in ("passage", "document", "fact")}
        passages = conn.execute("""SELECT p.id, p.section, p.page, p.text, d.id AS document_id, d.filename
            FROM passage p JOIN document d ON d.id = p.document_id
            WHERE p.id = ANY(%s) AND d.version_id = %s
              AND (d.owner_profile_id IS NULL OR d.owner_profile_id = %s) ORDER BY p.id""",
                                (targets["passage"], version, profile_id)).fetchall()
        for p in passages:
            node(f"document:{p['document_id']}", "document", p["filename"] or "Tender document")
            node(f"passage:{p['id']}", "passage", p["section"] or f"Passage {p['id']}", p["text"],
                 passage_id=p["id"], page=p["page"])
            edge(f"passage:{p['id']}", f"document:{p['document_id']}", "part of")
        # Dependency target_type=document names document_ref, not the document table.
        for d in conn.execute("""SELECT id, label FROM document_ref WHERE id = ANY(%s) AND version_id = %s
            AND (owner_profile_id IS NULL OR owner_profile_id = %s) ORDER BY id""", (targets["document"], version, profile_id)):
            node(f"document_ref:{d['id']}", "document", d["label"], "Referenced document; this link does not establish that the file was read.")
        for f in conn.execute("SELECT id, label, evidence_status FROM profile_fact WHERE id = ANY(%s) AND profile_id = %s ORDER BY id",
                              (targets["fact"], profile_id)):
            node(f"fact:{f['id']}", "fact", f["label"], "Current evidence status: " + f["evidence_status"].replace("_", " "))
        labels = {"source": "comes from", "reference": "references", "definition": "defined by",
                  "parameter": "depends on", "read": "consulted", "fact": "uses fact"}
        for d in deps:
            target = f"{'document_ref' if d['target_type'] == 'document' else d['target_type']}:{d['target_id']}"
            if d["target_type"] == "field":
                node(target, "field", d["target_id"].replace(".", " · "), "Tender field used by the recorded check")
            edge(f"requirement:{d['requirement_id']}", target, labels.get(d["kind"], d["kind"]))
        pids = [p["id"] for p in passages]
        for e in conn.execute("""SELECT from_passage_id, to_passage_id, kind FROM passage_edge
            WHERE version_id = %s AND from_passage_id = ANY(%s) AND to_passage_id = ANY(%s)
            ORDER BY from_passage_id, to_passage_id, kind""", (version, pids, pids)):
            edge(f"passage:{e['from_passage_id']}", f"passage:{e['to_passage_id']}",
                 "references" if e["kind"] == "REFERENCES" else "defined by")
        out["nodes"] = list(nodes.values())
        out["edges"] = [{"source": s, "target": t, "label": label} for s, t, label in sorted(edges)]
        return out
