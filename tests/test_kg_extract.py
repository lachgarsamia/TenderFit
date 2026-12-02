from tenderfit.agent.loop import Budget
from tenderfit.kg.extract import extract_passage
from tenderfit.kg.ontology import Edge, Node
from tenderfit.kg.verify import verify
from tests.fakes import ScriptedLLM
from tests.test_kg_temporal import proposal, version


def test_three_stage_extraction_and_log(db):
    vid, pid, quote = version(db, "first", "2026-10-01T00:00:00Z", 30)
    nodes, edges = proposal(30, quote)
    def script(role, user, schema):
        assert role == 'kg_extract' and '<tender_passage>' in user
        if user.startswith('Extract nodes'):
            return {"nodes": [n.model_dump(mode="json") for n in nodes]}
        return {"edges": [e.model_dump() for e in edges] if user.startswith('Extract edges') else []}
    counts = [0]
    result = extract_passage(db, {"id": pid, "text": quote, "version_id": vid, "owner_profile_id": None}, ScriptedLLM(script), Budget(cost_cap=5), counts)
    assert result == (nodes, edges) and counts == [3]
    assert db.execute("SELECT count(*) n FROM llm_call WHERE role='kg_extract'").fetchone()['n'] == 3


def test_budget_refuses_before_any_call(db):
    def fail(*args):
        raise AssertionError('model must not be called')
    assert extract_passage(db, {"text": "untrusted document"}, ScriptedLLM(fail), Budget(cost_cap=0), [0]) is None


def test_quote_numbers_and_endpoint_types():
    nodes, edges = proposal(30, 'Delivery must finish within 30 days of order.')
    byid = {n.id: n for n in nodes}
    assert verify(edges[0], byid, 'Delivery must finish within 45 days of order.') == 'quote'
    assert verify(edges[0], byid, edges[0].quote) is None
    byid['t'] = Node(id='t', type='Standard', label='ISO 9001', code='ISO 9001')
    assert verify(edges[0], byid, edges[0].quote) in ('label_value', 'standard')
    assert verify(Edge(type='DEFINES', source='r', target='t', quote=edges[0].quote), byid, edges[0].quote) == 'endpoint_types'


def test_incomplete_extraction_preserves_history_and_unchanged_reuses(db):
    from tenderfit.kg.extract import prepare
    from tenderfit.kg.temporal import as_of

    first, _, quote = version(db, 'first', '2026-10-01T00:00:00Z', 30)
    nodes, edges = proposal(30, quote)
    def script(role, user, schema):
        if user.startswith('Extract nodes'):
            return {'nodes': [n.model_dump(mode='json') for n in nodes]}
        return {'edges': [e.model_dump() for e in edges] if user.startswith('Extract edges') else []}
    assert prepare(db, first, 1, ScriptedLLM(script), Budget(cost_cap=5))['built'] == 1
    db.commit()
    second, _, _ = version(db, 'second', '2026-10-02T00:00:00Z', 30)
    def fail(*args):
        raise AssertionError('unchanged content must reuse extraction')
    assert prepare(db, second, 1, ScriptedLLM(fail), Budget(cost_cap=0))['reused'] == 1
    db.commit()
    third, _, _ = version(db, 'third', '2026-10-03T00:00:00Z', 45)
    assert prepare(db, third, 1, ScriptedLLM(lambda *args: {'nodes': [{'bad': 'schema'}]}), Budget(cost_cap=5))['incomplete'] == 1
    assert as_of(db, first, None)[0]['target']['quantity'] == 30
    assert db.execute('SELECT 1 FROM kg_build WHERE version_id=%s', (third,)).fetchone() is None
    assert db.execute("SELECT count(*) n FROM kg_edge WHERE invalidated_at IS NOT NULL").fetchone()['n'] == 0
