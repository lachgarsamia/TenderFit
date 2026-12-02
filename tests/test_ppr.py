import numpy as np
import pytest
from scipy import sparse

from tenderfit.kg.resolve import GraphNode, link_seeds, merge_proposals
from tenderfit.kg.temporal import publish, reusable
from tenderfit.retrieval import ppr
from tenderfit.retrieval.ppr import personalized_pagerank
from tests.test_kg_temporal import proposal, version


def matrix(n, edges):
    rows = [a for a, b in edges] + [b for a, b in edges]
    cols = [b for a, b in edges] + [a for a, b in edges]
    return sparse.csr_matrix(([1.0] * len(rows), (rows, cols)), shape=(n, n))


def test_two_hop_answer_outranks_a_one_hop_distractor():
    # 0 seed; 1-6 entities the seed and the answer share; 7 a one-hop distractor; 8 the answer, two hops away by six paths.
    w = matrix(9, [(0, b) for b in range(1, 7)] + [(0, 7)] + [(b, 8) for b in range(1, 7)])
    scores, iterations = personalized_pagerank(w, {0: 1.0}, d=0.5)
    assert scores[8] > scores[7]
    assert abs(scores.sum() - 1) < 1e-9 and iterations < 50


def test_scores_are_deterministic_and_dangling_mass_returns_to_seeds():
    w = matrix(5, [(0, 1), (1, 2)])  # nodes 3 and 4 have no edges
    a, _ = personalized_pagerank(w, {0: 0.5, 3: 0.5})
    b, _ = personalized_pagerank(w, {0: 0.5, 3: 0.5})
    assert np.array_equal(a, b) and abs(a.sum() - 1) < 1e-9 and a[4] == 0
    with pytest.raises(ValueError):
        personalized_pagerank(w, {0: 1.0}, d=1.0)
    assert personalized_pagerank(w, {}, 0.5)[0].sum() == 0


def test_seed_linking_prefers_exact_values_then_embeddings():
    nodes = [GraphNode(1, "Threshold", {"label": "Delivery window", "quantity": 30, "unit": "days", "comparator": "<="}),
             GraphNode(2, "Standard", {"label": "ISO", "code": "ISO 9001"}), GraphNode(3, "DefinedTerm", {"label": "Working Days"})]
    assert link_seeds(nodes, "Deliver within 30 days of order") == [1]
    assert link_seeds(nodes, "Hold ISO 9001 certification") == [2]

    class Same:
        def encode(self, texts):
            return [[1.0, 0.0] if "work" in t.lower() or "business" in t.lower() else [0.0, 1.0] for t in texts]

    assert link_seeds(nodes, "Five business days notice", emb=Same()) == [3]
    terms = [GraphNode(4, "DefinedTerm", {"label": "Working Day"}), GraphNode(5, "DefinedTerm", {"label": "Business Day"})]
    proposed = merge_proposals(terms, Same())
    assert proposed and proposed[0]["a_label"] == "Working Day"  # proposed and logged, never merged


def test_graph_holds_only_verified_edges_and_this_suppliers_passages(db):
    a = db.execute("INSERT INTO business_profile (name) VALUES ('a') RETURNING id").fetchone()["id"]
    b = db.execute("INSERT INTO business_profile (name) VALUES ('b') RETURNING id").fetchone()["id"]
    db.commit()
    vid, pid, quote = version(db, "first", "2026-10-01T00:00:00Z", 30, a)
    publish(db, vid, pid, "delivery", *proposal(30, quote), a)
    req = {"statement": "Deliver within 30 days", "quote": "within 30 days of order", "passage_id": pid}
    hits = ppr.rank(db, vid, req, a)
    assert [h["id"] for h in hits] == [pid] and "Threshold" in hits[0]["why"]
    assert ppr.rank(db, vid, req, b) == []  # another supplier's upload never enters the graph
    vid2, pid2, quote2 = version(db, "second", "2026-10-02T00:00:00Z", 45, None)
    publish(db, vid2, pid2, "delivery", *proposal(999, quote2), None)  # fails the value check: unverified
    assert ppr.build(db, vid2, None).keys == []


def test_carried_verdict_reopens_when_an_edge_on_its_path_is_superseded(db):
    v1, p1, q1 = version(db, "first", "2026-10-01T00:00:00Z", 30)
    publish(db, v1, p1, "delivery", *proposal(30, q1), None)
    v2, p2, q2 = version(db, "second", "2026-10-02T00:00:00Z", 30)
    publish(db, v2, p2, "delivery", *proposal(30, q2), None)
    v3, p3, q3 = version(db, "third", "2026-10-03T00:00:00Z", 45)
    publish(db, v3, p3, "delivery", *proposal(45, q3), None)
    db.commit()
    verdict = make_verdict(db, v1, p1)
    assert reusable(db, verdict, v1, v2, p2, None)       # the edge was extended, not changed
    assert not reusable(db, verdict, v1, v3, p3, None)   # the 30-day edge was closed and superseded by 45 days
    assert reusable(db, verdict, v1, v1, p1, None)


def make_verdict(db, vid, pid):
    from tenderfit.profile.seed import seed
    profile = seed(db)["Atlas Furniture"]
    lot = db.execute("SELECT id FROM lot LIMIT 1").fetchone()["id"]
    aid = db.execute("""INSERT INTO assessment (lot_id, profile_id, version_id, status) VALUES (%s, %s, %s, 'done') RETURNING id""",
                     (lot, profile, vid)).fetchone()["id"]
    rid = db.execute("""INSERT INTO requirement (version_id, passage_id, statement, quote, category, obligation)
                        VALUES (%s, %s, 'Deliver within 30 days', 'within 30 days', 'delivery', 'mandatory') RETURNING id""",
                     (vid, pid)).fetchone()["id"]
    vid_ = db.execute("""INSERT INTO verdict (assessment_id, requirement_id, status, reason, decided_by, retrieval)
                         VALUES (%s, %s, 'met', 'r', 'model', %s) RETURNING id""",
                      (aid, rid, '[{"passage_id": %d}]' % pid)).fetchone()["id"]
    db.commit()
    return vid_


def link_fixture(db, rid, when, owner=None):
    from tests.test_kg_temporal import hashlib
    vid, pid, _ = version(db, rid, when, 30)
    doc = db.execute("SELECT document_id FROM passage WHERE id=%s", (pid,)).fetchone()["document_id"]

    def add(document, ordinal, section, text):
        return db.execute("INSERT INTO passage (document_id,ordinal,section,page,text,sha256) VALUES (%s,%s,%s,1,%s,%s) RETURNING id",
                          (document, ordinal, section, text, hashlib.sha256(text.encode()).hexdigest())).fetchone()["id"]
    source = add(doc, 2, "Delivery", "Deliver to the sites listed in Appendix C.")
    target = add(doc, 3, "Appendix C", "Appendix C: Leeds and York campuses.")
    db.execute("INSERT INTO passage_edge (version_id, from_passage_id, to_passage_id, kind, label) VALUES (%s,%s,%s,'REFERENCES','Appendix C')",
               (vid, source, target))
    other = db.execute("INSERT INTO business_profile (name) VALUES (%s) RETURNING id", (f"private-{rid}",)).fetchone()["id"]
    private_doc = db.execute("INSERT INTO document (version_id,origin,access,filename,owner_profile_id) VALUES (%s,'upload','read','mine.pdf',%s) RETURNING id",
                             (vid, other)).fetchone()["id"]
    secret = add(private_doc, 1, "Appendix C", "Appendix C: private pricing.")
    db.execute("INSERT INTO passage_edge (version_id, from_passage_id, to_passage_id, kind, label) VALUES (%s,%s,%s,'REFERENCES','Appendix C')",
               (vid, source, secret))
    db.commit()
    return vid, source, target, secret


def test_passage_edges_become_the_deterministic_tier_and_are_followed_forwards_only(db):
    from tenderfit.kg.deterministic import import_version
    from tenderfit.kg.temporal import as_of, graph_links
    vid, source, target, secret = link_fixture(db, "first", "2026-10-01T00:00:00Z")
    out = import_version(db, vid, None)
    assert out == {"copied": 1, "skipped": 0}, "the link into another owner's upload is never copied into the public graph"
    [edge] = as_of(db, vid, None)
    assert (edge["type"], edge["tier"], edge["status"], edge["quote"]) == ("REFERENCES", "deterministic", "verified", "Appendix C")
    assert [h["id"] for h in graph_links(db, vid, source, None)] == [target]
    assert graph_links(db, vid, target, None) == [], "a passage is not linked back to everything that refers to it"
    assert import_version(db, vid, None) == out  # idempotent
    v2, s2, t2, _ = link_fixture(db, "second", "2026-10-02T00:00:00Z")
    import_version(db, v2, None)
    assert [e["id"] for e in as_of(db, v2, None)] == [edge["id"]], "an unchanged link is extended, not duplicated"
    assert [h["id"] for h in graph_links(db, v2, s2, None)] == [t2]
