import hashlib
from datetime import datetime, timezone

import psycopg
import pytest

from tenderfit.ingest.importer import run_import
from tenderfit.kg.ontology import Edge, Node
from tenderfit.kg.temporal import as_of, graph_links, publish
from tests.factories import uk4
from tests.test_importer import NOW, T0, T1, fake


def version(db, rid, when, days, owner=None):
    run_import(db, fake([uk4(rid=rid, date=when)]), T0, T1, now=NOW)
    vid = db.execute("SELECT id FROM notice_version WHERE release_id=%s", (rid,)).fetchone()["id"]
    doc = db.execute("INSERT INTO document (version_id,origin,access,filename,owner_profile_id) VALUES (%s,'source','read','delivery.pdf',%s) RETURNING id", (vid, owner)).fetchone()["id"]
    text = f"Delivery must finish within {days} days of order."
    pid = db.execute("INSERT INTO passage (document_id,ordinal,section,page,text,sha256) VALUES (%s,1,'Delivery',1,%s,%s) RETURNING id", (doc, text, hashlib.sha256(text.encode()).hexdigest())).fetchone()["id"]
    db.commit()
    return vid, pid, text


def proposal(days, quote):
    nodes = [Node(id="r", type="Requirement", label="Delivery"), Node(id="t", type="Threshold", label="Delivery window", quantity=days, unit="days", comparator="<=")]
    return nodes, [Edge(type="REQUIRES", source="r", target="t", quote=quote)]


def test_bitemporal_history_and_unchanged_edges(db):
    v1, p1, q1 = version(db, "first", "2026-10-01T00:00:00Z", 30)
    ids = publish(db, v1, p1, "delivery", *proposal(30, q1), None)
    db.commit()
    before = datetime.now(timezone.utc)
    v2, p2, q2 = version(db, "second", "2026-10-02T00:00:00Z", 45)
    new = publish(db, v2, p2, "delivery", *proposal(45, q2), None)
    db.commit()
    assert as_of(db, v1, None)[0]["target"]["quantity"] == 30
    historical_id = as_of(db, v1, None)[0]["id"]
    assert db.execute("SELECT 1 FROM kg_evidence WHERE edge_id=%s AND passage_id=%s", (historical_id, p1)).fetchone()
    current = as_of(db, v2, None)
    assert len(current) == 1 and current[0]["target"]["quantity"] == 45
    assert current[0]["supersedes"] == ids[0]
    assert as_of(db, v2, None, known_at=before)[0]["target"]["quantity"] == 30
    v3, p3, q3 = version(db, "third", "2026-10-03T00:00:00Z", 45)
    assert publish(db, v3, p3, "delivery", *proposal(45, q3), None) == new
    assert publish(db, v3, p3, "delivery", *proposal(45, q3), None) == new
    assert db.execute("SELECT count(*) n FROM kg_node WHERE type='Requirement'").fetchone()["n"] == 1


def test_bad_quote_or_value_never_enters_retrieval(db):
    vid, pid, quote = version(db, "first", "2026-10-01T00:00:00Z", 30)
    publish(db, vid, pid, "delivery", *proposal(999, quote), None)
    assert as_of(db, vid, None) == []
    assert as_of(db, vid, None, include_unverified=True)[0]["failed_check"] == "quantity"
    assert graph_links(db, vid, pid, None) == []


def test_private_graph_scope_and_out_of_order_refusal(db):
    a = db.execute("INSERT INTO business_profile (name) VALUES ('a') RETURNING id").fetchone()["id"]
    b = db.execute("INSERT INTO business_profile (name) VALUES ('b') RETURNING id").fetchone()["id"]
    db.commit()
    vid, pid, quote = version(db, "later", "2026-10-02T00:00:00Z", 30, a)
    with pytest.raises(ValueError, match="scope"):
        publish(db, vid, pid, "delivery", *proposal(30, quote), b)
    publish(db, vid, pid, "delivery", *proposal(30, quote), a)
    assert len(as_of(db, vid, a)) == 1
    assert as_of(db, vid, b, include_unverified=True) == []
    assert as_of(db, vid, None, include_unverified=True) == []
    edge = as_of(db, vid, a)[0]
    with pytest.raises(psycopg.errors.RaiseException), db.transaction():
        db.execute("UPDATE kg_edge SET owner_profile_id=%s WHERE id=%s", (b, edge["id"]))
    db.commit()
    early, p2, q2 = version(db, "earlier", "2026-10-01T00:00:00Z", 20, a)
    with pytest.raises(ValueError, match="out-of-order"):
        publish(db, early, p2, "delivery", *proposal(20, q2), a)


def test_two_hop_term_path_excludes_unverified_and_other_supplier(db):
    from tenderfit.retrieval.search import search
    from tests.test_retrieval import BagEmbedder

    vid, pid, _ = version(db, 'first', '2026-10-01T00:00:00Z', 30)
    doc = db.execute('SELECT document_id FROM passage WHERE id=%s', (pid,)).fetchone()['document_id']
    def add(ordinal, text, document=doc):
        return db.execute('INSERT INTO passage (document_id,ordinal,section,page,text,sha256) VALUES (%s,%s,%s,1,%s,%s) RETURNING id',
                          (document, ordinal, 'Definitions', text, hashlib.sha256(text.encode()).hexdigest())).fetchone()['id']
    requirement = 'Delivery is measured in Working Days.'
    db.execute('UPDATE passage SET text=%s WHERE id=%s', (requirement, pid))
    definition = 'Calendar: Working Days means Monday to Friday.'
    target = add(2, definition)
    term = Node(id='term', type='DefinedTerm', label='Working Days')
    publish(db, vid, pid, 'requirement', [Node(id='req', type='Requirement', label='Delivery'), term],
            [Edge(type='USES_TERM', source='req', target='term', quote=requirement)], None)
    publish(db, vid, target, 'definition', [Node(id='def', type='Passage', label='Calendar'), term],
            [Edge(type='DEFINES', source='def', target='term', quote=definition)], None)
    wrong = add(3, 'A completely unrelated sentence.')
    publish(db, vid, wrong, 'bad-definition', [Node(id='bad', type='Passage', label='Calendar'), term],
            [Edge(type='DEFINES', source='bad', target='term', quote=definition)], None)
    assert graph_links(db, vid, pid, None, max_hops=1) == []
    assert [e['id'] for e in graph_links(db, vid, pid, None)] == [target]
    # Search rechecks ownership even if a caller hands it a hostile graph link.
    owner = db.execute("INSERT INTO business_profile (name) VALUES ('private') RETURNING id").fetchone()['id']
    private_doc = db.execute("INSERT INTO document (version_id,origin,access,owner_profile_id) VALUES (%s,'upload','read',%s) RETURNING id", (vid, owner)).fetchone()['id']
    private = add(1, 'Secret Working Days definition', private_doc)
    hits = search(db, vid, 'Working Days', hybrid=False, profile_id=None, emb=BagEmbedder(),
                  graph_links=[{'id': private, 'kind': 'KG', 'label': 'secret'}])
    assert private not in [h.id for h in hits]
