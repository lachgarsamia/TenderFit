"""Knowledge-graph completeness (spec 2.2-2.4): the SUPERSEDES relation, merge audit records, duplicate-label
disambiguation and the optional entailment check."""
import psycopg
import pytest

from tenderfit.kg.ontology import Edge, Node
from tenderfit.kg.resolve import decide_merge, propose_merges
from tenderfit.kg.temporal import ambiguous_labels, as_of, document_labels, publish, supersession_chain
from tenderfit.kg.verify import edge_statement
from tests.test_kg_temporal import proposal, version


def test_supersedes_is_a_relation_that_chains_across_versions(db):
    v1, p1, q1 = version(db, "first", "2026-10-01T00:00:00Z", 30)
    [e1] = publish(db, v1, p1, "delivery", *proposal(30, q1), None)
    v2, p2, q2 = version(db, "second", "2026-10-02T00:00:00Z", 45)
    [e2] = publish(db, v2, p2, "delivery", *proposal(45, q2), None)
    v3, p3, q3 = version(db, "third", "2026-10-03T00:00:00Z", 60)
    [e3] = publish(db, v3, p3, "delivery", *proposal(60, q3), None)
    db.commit()
    rows = db.execute("SELECT new_edge, old_edge, version_id FROM kg_supersession ORDER BY new_edge").fetchall()
    assert {(r["new_edge"], r["old_edge"]) for r in rows} >= {(e2, e1), (e3, e2)}
    assert next(r for r in rows if r["new_edge"] == e3)["version_id"] == v3
    assert supersession_chain(db, e3, None) == [e3, e2, e1]
    assert as_of(db, v3, None)[0]["supersedes"] == e2  # the pointer still works for existing readers


def test_supersession_cannot_cross_suppliers(db):
    a = db.execute("INSERT INTO business_profile (name) VALUES ('a') RETURNING id").fetchone()["id"]
    v1, p1, q1 = version(db, "first", "2026-10-01T00:00:00Z", 30)
    [public] = publish(db, v1, p1, "delivery", *proposal(30, q1), None)
    v2, p2, q2 = version(db, "second", "2026-10-02T00:00:00Z", 45, a)
    [private] = publish(db, v2, p2, "delivery", *proposal(45, q2), a)
    db.commit()
    with pytest.raises(psycopg.errors.RaiseException, match="scope"), db.transaction():
        db.execute("INSERT INTO kg_supersession (new_edge, old_edge, ocid, version_id, owner_profile_id) "
                   "SELECT %s, %s, ocid, %s, %s FROM kg_edge WHERE id = %s", (private, public, v2, a, private))
    assert supersession_chain(db, private, None) == [private]


class Labels:
    """Two labels count as the same term when they share their first word."""
    def encode(self, texts):
        return [[1.0, 0.0] if t.lower().startswith(("working", "business")) else [0.0, 1.0] for t in texts]


def _terms(db, owner=None):
    vid, pid, _ = version(db, "terms", "2026-10-01T00:00:00Z", 30, owner)
    text = "Working Day and Business Day mean any day other than a weekend."
    db.execute("UPDATE passage SET text = %s WHERE id = %s", (text, pid))
    nodes = [Node(id="p", type="Passage", label="Definitions"), Node(id="w", type="DefinedTerm", label="Working Day"),
             Node(id="b", type="DefinedTerm", label="Business Day")]
    edges = [Edge(type="DEFINES", source="p", target="w", quote="Working Day"), Edge(type="DEFINES", source="p", target="b", quote="Business Day")]
    publish(db, vid, pid, "defs", nodes, edges, owner)
    db.commit()
    return vid


def test_merge_proposals_are_stored_decided_once_and_never_merge_nodes(db):
    vid = _terms(db)
    [audit] = propose_merges(db, vid, None, Labels())
    assert propose_merges(db, vid, None, Labels()) == []  # idempotent
    row = db.execute("SELECT * FROM kg_merge_audit WHERE id = %s", (audit,)).fetchone()
    assert {row["a_label"], row["b_label"]} == {"Working Day", "Business Day"} and row["decision"] == "proposed"
    assert row["score"] > 0.9 and "similarity" in row["reason"]
    nodes = db.execute("SELECT count(*) n FROM kg_node WHERE type = 'DefinedTerm'").fetchone()["n"]
    assert decide_merge(db, audit, True, "reviewer@example.test", None)["decision"] == "accepted"
    with pytest.raises(ValueError, match="already accepted"):
        decide_merge(db, audit, False, "reviewer@example.test", None)
    assert db.execute("SELECT count(*) n FROM kg_node WHERE type = 'DefinedTerm'").fetchone()["n"] == nodes


def test_another_supplier_cannot_see_or_decide_a_private_merge(db):
    a = db.execute("INSERT INTO business_profile (name) VALUES ('a') RETURNING id").fetchone()["id"]
    b = db.execute("INSERT INTO business_profile (name) VALUES ('b') RETURNING id").fetchone()["id"]
    db.commit()
    vid = _terms(db, a)
    assert propose_merges(db, vid, b, Labels()) == []
    [audit] = propose_merges(db, vid, a, Labels())
    with pytest.raises(LookupError):
        decide_merge(db, audit, True, "b@example.test", b)


def _documents(db, vid, names):
    return [db.execute("INSERT INTO document (version_id,origin,access,filename) VALUES (%s,'source','read',%s) RETURNING id",
                       (vid, n)).fetchone()["id"] for n in names]


def test_duplicate_document_labels_get_distinct_stable_slots(db):
    vid, pid, _ = version(db, "dup", "2026-10-01T00:00:00Z", 30)
    first, second, other = _documents(db, vid, ["Appendix C.pdf", "Appendix C.pdf", "Pricing.pdf"])
    for d in (first, second):
        db.execute("INSERT INTO document_ref (version_id, label, document_id) VALUES (%s, 'Appendix C', %s)", (vid, d))
    labels = document_labels(db, vid)
    assert labels[first] == "Appendix C #1" and labels[second] == "Appendix C #2" and labels[other] == "Pricing.pdf"
    assert document_labels(db, vid) == labels, "the suffix is stable"
    assert ambiguous_labels(db, vid, None) == {"appendix c"}


def test_an_edge_to_an_ambiguous_document_is_not_verified(db):
    vid, pid, _ = version(db, "dup", "2026-10-01T00:00:00Z", 30)
    text = "Deliver to the sites listed in Appendix C."
    db.execute("UPDATE passage SET text = %s WHERE id = %s", (text, pid))
    nodes = [Node(id="r", type="Requirement", label="Deliver to the sites"), Node(id="d", type="Document", label="Appendix C")]
    edges = [Edge(type="REFERENCES", source="r", target="d", quote="Deliver to the sites listed in Appendix C")]
    publish(db, vid, pid, "ambiguous", nodes, edges, None, ambiguous=frozenset({"appendix c"}))
    [edge] = as_of(db, vid, None, include_unverified=True)
    assert (edge["status"], edge["failed_check"]) == ("unverified", "ambiguous_document")


class FixedNLI:
    def __init__(self, entailment):
        self.entailment, self.seen = entailment, []

    def predict(self, pairs):
        self.seen += pairs
        return [(self.entailment, 1 - self.entailment, 0.0) for _ in pairs]


@pytest.mark.parametrize("score,status", [(0.9, "verified"), (0.2, "unverified")])
def test_optional_entailment_check_scores_every_llm_edge(db, score, status):
    vid, pid, quote = version(db, f"nli-{status}", "2026-10-01T00:00:00Z", 30)
    model = FixedNLI(score)
    publish(db, vid, pid, "delivery", *proposal(30, quote), None, nli=model)
    [edge] = as_of(db, vid, None, include_unverified=True)
    assert edge["status"] == status and edge["entailment"] == pytest.approx(score)
    assert model.seen == [(quote, "Delivery requires at most 30 days.")]
    if status == "unverified":
        assert edge["failed_check"] == "entailment"


def test_without_the_flag_no_entailment_score_is_stored(db):
    vid, pid, quote = version(db, "plain", "2026-10-01T00:00:00Z", 30)
    publish(db, vid, pid, "delivery", *proposal(30, quote), None)
    [edge] = as_of(db, vid, None)
    assert edge["entailment"] is None
    nodes, edges = proposal(30, quote)
    assert edge_statement(edges[0], {n.id: n for n in nodes}) == "Delivery requires at most 30 days."
