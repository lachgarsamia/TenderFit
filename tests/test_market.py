"""Phase 1c (spec 4, 5.7): award records, the public corpus graph, checked summaries, global search and the Market Analyst.
Every model here is scripted; no number in an answer or card survives unless a cited fact-sheet row states it."""
import re

import pytest

from tenderfit.agent.loop import Budget
from tenderfit.agents import market_analyst
from tenderfit.ingest.importer import run_import
from tenderfit.kg.temporal import publish
from tenderfit.market import awards, communities
from tenderfit.market.search import global_search, supported
from tests.factories import notice_doc, uk4
from tests.fakes import ScriptedLLM
from tests.test_agent import turn
from tests.test_importer import NOW, T0, T1, fake
from tests.test_kg_temporal import proposal, version

pytest.importorskip("leidenalg")


def award(ocid, rid, supplier, sme, value, bids=None, date="2026-10-01T12:00:00Z"):
    r = {"ocid": ocid, "id": rid, "date": date, "tag": ["award"],
         "parties": [{"id": supplier, "name": supplier.title(), "details": {"scale": "sme" if sme else "large"}}],
         "awards": [{"id": "1", "suppliers": [{"id": supplier, "name": supplier.title()}], "value": {"amount": value, "currency": "GBP"},
                     "documents": [notice_doc(rid, "UK6", "awardNotice")]}]}
    if bids is not None:
        r["bids"] = {"statistics": [{"id": "1", "measure": "bids", "value": bids}]}
    return r


def buyer(release, bid, name):
    release["buyer"] = {"id": bid, "name": name}
    return release


@pytest.fixture
def corpus(db):
    releases = []
    for i in range(4):  # furniture for one university: two suppliers, four procurements
        oc = f"ocds-f-{i}"
        releases.append(buyer(uk4(ocid=oc, rid=f"f{i}", cpv="39160000", region="UKE"), "B-UNI", "Northfield University"))
        releases.append(award(oc, f"fa{i}", "desko" if i % 2 else "chairco", i % 2 == 0, 100000 + 10000 * i, bids=3 + i))
    for i in range(3):  # cleaning for a council: a separate cluster
        oc = f"ocds-c-{i}"
        releases.append(buyer(uk4(ocid=oc, rid=f"c{i}", cpv="90910000", region="UKD"), "B-CNL", "Pennine Council"))
        releases.append(award(oc, f"ca{i}", "shine", True, 50000))
    run_import(db, fake(releases), T0, T1, now=NOW)
    out = awards.refresh(db)
    db.commit()
    return out


def test_award_normalisation_keeps_supplier_size_bids_and_falls_back_to_the_tender_notice():
    r = award("ocds-x", "a1", "desko", True, 120000, bids=4)
    rows = awards.normalise_award(r, "UK6", {"buyer_id": "B", "buyer_name": "Buyer", "cpv": ["39160000"], "regions": ["UKE"]})
    assert rows == [{**rows[0], "supplier_id": "desko", "supplier_sme": True, "bids": 4, "awarded_value": 120000.0,
                     "buyer_name": "Buyer", "cpv": ["39160000"], "regions": ["UKE"]}]
    del r["bids"]
    assert awards.normalise_award(r, "UK6", None)[0]["bids"] is None, "no bid count is invented"


def test_refresh_is_idempotent(db, corpus):
    assert corpus == {"notices": 7, "awards": 7}
    assert awards.refresh(db) == {"notices": 0, "awards": 0}


def test_build_is_deterministic_and_fact_sheets_come_from_sql(db, corpus):
    a = communities.build(db)
    b = communities.build(db)
    sets = [{tuple(c["procurements"]) for c in db.execute("SELECT procurements FROM corpus_community WHERE build_id=%s AND level=0", (x,))}
            for x in (a, b)]
    assert sets[0] == sets[1]
    assert any(set(s) == {f"ocds-c-{i}" for i in range(3)} for s in sets[0]), "the council's cleaning work is its own community"
    furniture = db.execute("""SELECT * FROM corpus_community WHERE build_id=%s AND level=0 AND 'ocds-f-0' = ANY(procurements)""", (a,)).fetchone()
    sheet = {(r["measure"], r["label"]): r["value"] for r in furniture["fact_sheet"]}
    assert sheet[("procurements", "procurements in this group")] == 4
    assert sheet[("median awarded value", "median awarded value (GBP)")] == 115000.0
    assert sheet[("awards to SMEs", "awards to SMEs, of 4 with supplier size stated")] == 2
    assert furniture["summary_status"] == "fact_sheet_only" and furniture["summary"] is None, "no model, no summary"


def test_a_summary_with_a_number_not_in_the_fact_sheet_is_regenerated_once_then_dropped(db, corpus):
    calls = []

    def bad_then_good(role, user, schema):
        calls.append(role)
        return {"summary": "Thirty-seven procurements." if len(calls) % 2 else "Four procurements, mostly desks."}
    sheet = [{"id": "r1", "measure": "procurements", "label": "procurements in this group", "value": 4}]
    assert communities.summarise(db, ScriptedLLM(bad_then_good), sheet, Budget(cost_cap=1))[:2] == ("Four procurements, mostly desks.", "summary")
    assert calls == ["market_summary", "market_summary"]
    always_bad = ScriptedLLM(lambda role, user, schema: {"summary": "There were 99 bids."})
    assert communities.summarise(db, always_bad, sheet, Budget(cost_cap=1))[:2] == (None, "fact_sheet_only")
    assert len(always_bad.users) == 2, "regenerated exactly once"


def test_lazy_build_summarises_only_what_a_query_touches(db, corpus):
    build_id = communities.build(db, ScriptedLLM(lambda *a: {"summary": "x"}), lazy=True)
    assert {r["summary_status"] for r in db.execute("SELECT summary_status FROM corpus_community WHERE build_id=%s", (build_id,))} == {"pending"}

    def script(role, user, schema):
        return {"summary": "A group of procurements."} if role == "market_summary" else {"points": []}
    global_search(db, "cleaning council", ScriptedLLM(script), Budget(cost_cap=1), build_id=build_id)
    statuses = [r["summary_status"] for r in db.execute("SELECT summary_status FROM corpus_community WHERE build_id=%s", (build_id,))]
    assert "summary" in statuses


def test_global_search_drops_points_whose_numbers_no_cited_row_states(db, corpus):
    build_id = communities.build(db)
    c = db.execute("SELECT id FROM corpus_community WHERE build_id=%s AND 'ocds-c-0' = ANY(procurements) ORDER BY level DESC LIMIT 1",
                   (build_id,)).fetchone()["id"]

    def script(role, user, schema):
        if role == "market_map":
            if f'"{c}:r1"' not in user:
                return {"points": []}
            return {"points": [{"text": "Pennine Council published 3 procurements.", "rows": [f"{c}:r2"]},
                               {"text": "There were 12 bids on average.", "rows": [f"{c}:r2"]},
                               {"text": "Uncited claim of 3.", "rows": []}]}
        raise AssertionError("one surviving point needs no reduce step")
    a = global_search(db, "Which council buys cleaning?", ScriptedLLM(script), Budget(cost_cap=1), build_id=build_id)
    assert [p["text"] for p in a.answer] == ["Pennine Council published 3 procurements."] and a.dropped == 2
    assert set(a.rows) == {f"{c}:r2"} and a.rows[f"{c}:r2"]["value"] == 3
    plain = global_search(db, "Which council buys cleaning?", None, Budget(cost_cap=1), build_id=build_id)
    assert plain.mode == "fact_sheets" and all(supported(p, plain.rows) for p in plain.answer)


def test_market_analyst_card_is_bounded_logged_and_checked(db, corpus):
    communities.build(db)
    opp = db.execute("SELECT id FROM opportunity WHERE ocid = 'ocds-f-1'").fetchone()["id"]
    state = {"n": 0, "rows": None}

    def tool_script(messages):
        state["n"] += 1
        if state["n"] == 1:
            return turn(("similar_procurements", {}))
        if state["n"] == 2:
            return turn(("record_verdict", {"status": "met"}))
        rid = re.findall(r"(\d+:r\d+)", str(messages))[0]
        return turn(("write_card", {"points": [{"text": "This kind of work is bought often.", "rows": [rid]},
                                               {"text": "Typically 42 bidders.", "rows": [rid]}]}))
    out = market_analyst.card(db, opp, _profile(db), ScriptedLLM(lambda *a: {}, tool_script))
    assert [p["text"] for p in out["points"]] == ["This kind of work is bought often."] and out["dropped"] == 1
    run = db.execute("SELECT * FROM agent_run WHERE role = 'market_analyst' ORDER BY id DESC LIMIT 1").fetchone()
    assert run["status"] == "done" and run["outcome"]["refused_tools"] == ["record_verdict"]
    assert [s["tool"] for s in db.execute("SELECT tool FROM agent_step WHERE run_id=%s ORDER BY step", (run["id"],))][0] == "similar_procurements"
    assert market_analyst.latest(db, opp, _profile(db))["id"] == out["id"]
    assert db.execute("SELECT count(*) n FROM verdict").fetchone()["n"] == 0, "a card never writes a verdict"


def _profile(db, name="Atlas"):
    row = db.execute("SELECT id FROM business_profile WHERE name = %s", (name,)).fetchone()
    if row:
        return row["id"]
    pid = db.execute("INSERT INTO business_profile (name) VALUES (%s) RETURNING id", (name,)).fetchone()["id"]
    db.commit()
    return pid


def test_a_market_card_belongs_to_the_supplier_that_asked(db, corpus):
    communities.build(db)
    opp = db.execute("SELECT id FROM opportunity WHERE ocid = 'ocds-f-1'").fetchone()["id"]
    llm = ScriptedLLM(lambda *a: {}, lambda m: turn(("write_card", {"points": []})))
    market_analyst.card(db, opp, _profile(db, "Atlas"), llm)
    assert market_analyst.latest(db, opp, _profile(db, "Pennine")) is None


def test_private_graph_edges_never_enter_the_public_corpus(db):
    a = _profile(db, "Atlas")
    vid, pid, quote = version(db, "public", "2026-10-01T00:00:00Z", 30)
    publish(db, vid, pid, "delivery", *proposal(30, quote), None)
    pv, pp, pq = version(db, "private", "2026-10-01T06:00:00Z", 12, a)
    publish(db, pv, pp, "delivery-private", *proposal(12, pq), a)
    db.commit()
    nodes, edges = communities.graph_rows(db)
    patterns = {label for (t, _), label in nodes.items() if t == "RequirementPattern"}
    assert patterns == {"Delivery window <= 30 days"}, "the supplier's private 12-day edge stays out"
