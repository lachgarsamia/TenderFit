"""Supplier isolation and opt-in switches for the research endpoints."""
from tests.conftest import as_supplier
from tests.test_gap_strategist import actions_for
from tests.test_isolation import world  # noqa: F401  (fixture)
from tests.test_simulation import base  # noqa: F401  (fixture)


def test_gap_plan_is_off_unless_enabled_and_scoped_to_the_supplier(base, monkeypatch):  # noqa: F811
    db = base["db"]
    atlas, pennine = as_supplier(db, base["atlas"]), as_supplier(db, base["pennine"])
    body = {"actions": actions_for(base)}
    assert atlas.post(f"/assessments/{base['a']}/gap-plan", json=body).status_code == 404
    monkeypatch.setattr("tenderfit.config.settings.gap_plan_enabled", True)
    r = atlas.post(f"/assessments/{base['a']}/gap-plan", json=body)
    assert r.status_code == 200 and r.json()["hypothetical"] is True
    assert pennine.post(f"/assessments/{base['a']}/gap-plan", json=body).status_code == 404


def test_proposals_agent_runs_and_kg_are_invisible_to_another_supplier(base, monkeypatch):  # noqa: F811
    db = base["db"]
    eid = db.execute("""INSERT INTO evidence_file (profile_id, kind, sha256, filename) VALUES (%s, 'insurance', 'x', 's.txt')
                        RETURNING id""", (base["atlas"],)).fetchone()["id"]
    pid = db.execute("""INSERT INTO profile_fact_proposal (profile_id, evidence_file_id, page, attribute, label, value, quote, checks)
                        VALUES (%s, %s, 1, 'insurance', 'PL', '{}', 'q', '{}') RETURNING id""", (base["atlas"], eid)).fetchone()["id"]
    db.execute("INSERT INTO agent_run (role, assessment_id, profile_id) VALUES ('orchestrator', %s, %s)", (base["a"], base["atlas"]))
    db.commit()
    atlas, pennine = as_supplier(db, base["atlas"]), as_supplier(db, base["pennine"])
    assert [p["id"] for p in atlas.get("/profile/proposals").json()] == [pid]
    assert pennine.get("/profile/proposals").json() == []
    assert pennine.post(f"/profile/proposals/{pid}/decide", json={"accept": True}).status_code == 404
    assert len(atlas.get(f"/assessments/{base['a']}/agent-runs").json()) == 1
    assert pennine.get(f"/assessments/{base['a']}/agent-runs").status_code == 404
    assert pennine.post("/profile/proposals/build").status_code == 404  # the builder is an experiment, off by default
    r = atlas.get(f"/requirements/{base['lead']}/kg")
    assert r.status_code == 200 and r.json()["timeline"] == []
    assert atlas.get("/requirements/999999/kg").status_code == 404
