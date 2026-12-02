from tenderfit.api.graph import dependency_graph
from tests.conftest import as_supplier
from tests.test_soundness import world as world  # noqa: F401


def test_graph_records_sources_facts_and_fields_without_dangling_edges(world):
    db, atlas, lot, _, aid = world
    with as_supplier(db, atlas) as client:
        response = client.get(f"/lots/{lot}/graph")
    assert response.status_code == 200
    graph = response.json()
    assert graph["assessment_id"] == aid and graph["on_current_version"]
    nodes = {n["id"]: n for n in graph["nodes"]}
    assert {"lot", "requirement", "passage", "fact", "field", "document"} <= {n["kind"] for n in nodes.values()}
    assert any(n["label"] == "notice · deadline" for n in nodes.values())
    assert any(e["label"] == "comes from" for e in graph["edges"])
    assert any(e["label"] == "uses fact" for e in graph["edges"])
    assert all(e["source"] in nodes and e["target"] in nodes for e in graph["edges"])
    assert len(graph["edges"]) == len({tuple(e.values()) for e in graph["edges"]})
    assert dependency_graph(lot, atlas) == graph


def test_graph_is_supplier_scoped_and_excludes_private_targets(world):
    db, atlas, lot, _, aid = world
    other = db.execute("SELECT id FROM business_profile WHERE id <> %s ORDER BY id LIMIT 1", (atlas,)).fetchone()["id"]
    foreign = db.execute("SELECT id FROM profile_fact WHERE profile_id = %s LIMIT 1", (other,)).fetchone()["id"]
    row = db.execute("SELECT v.id, v.requirement_id, a.version_id FROM verdict v JOIN assessment a ON a.id = v.assessment_id WHERE a.id = %s LIMIT 1", (aid,)).fetchone()
    db.execute("""INSERT INTO dependency (requirement_id, version_id, kind, target_type, target_id, recorded_by, verdict_id)
        VALUES (%s, %s, 'fact', 'fact', %s, 'verdict', %s)""", (row["requirement_id"], row["version_id"], str(foreign), row["id"]))
    # A private source belonging to another supplier must never be exposed, even if referenced.
    doc = db.execute("""INSERT INTO document (version_id, filename, origin, access, owner_profile_id)
        VALUES (%s, 'PRIVATE.pdf', 'upload', 'read', %s) RETURNING id""", (row["version_id"], other)).fetchone()["id"]
    ref = db.execute("""INSERT INTO document_ref (version_id, label, kind, status, document_id, owner_profile_id)
        VALUES (%s, 'PRIVATE reference', 'document', 'read', %s, %s) RETURNING id""", (row["version_id"], doc, other)).fetchone()["id"]
    db.execute("""INSERT INTO dependency (requirement_id, version_id, kind, target_type, target_id, recorded_by, verdict_id)
        VALUES (%s, %s, 'read', 'document', %s, 'verdict', %s)""", (row["requirement_id"], row["version_id"], str(ref), row["id"]))
    db.commit()
    with as_supplier(db, atlas) as client:
        graph = client.get(f"/lots/{lot}/graph").json()
        assert f"fact:{foreign}" not in {n["id"] for n in graph["nodes"]}
        assert "PRIVATE" not in str(graph)
    with as_supplier(db, other) as client:
        empty = client.get(f"/lots/{lot}/graph").json()
        assert empty["assessment_id"] is None and empty["nodes"] == [] and empty["edges"] == []
        assert client.get("/lots/999999999/graph").status_code == 404


def test_graph_labels_stale_assessment_and_reports_limits(world, monkeypatch):
    db, atlas, lot, _, _ = world
    monkeypatch.setattr("tenderfit.api.graph.REQUIREMENT_LIMIT", 1)
    db.execute("UPDATE opportunity SET current_version_id = NULL WHERE id = (SELECT opportunity_id FROM lot WHERE id = %s)", (lot,))
    db.commit()
    graph = dependency_graph(lot, atlas)
    assert graph["truncated"] and not graph["on_current_version"]
    assert sum(n["kind"] == "requirement" for n in graph["nodes"]) == 1
