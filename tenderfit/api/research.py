"""Experimental research endpoints (Phases 1a-3). Each is off unless an operator turns it on, and none writes a verdict."""
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from tenderfit.agent.loop import Budget
from tenderfit.api.assessments import enqueue_assess
from tenderfit.api.deps import Identity, current_profile, current_user
from tenderfit.config import settings
from tenderfit.db import connect
from tenderfit.profile import service as profiles
from tenderfit.simulation.changes import SimulationConflict, SimulationNotFound

router = APIRouter()


def _enabled(flag: bool, name: str) -> None:
    if not flag:
        raise HTTPException(404, f"{name} is an experiment and is not enabled on this server")


class ActionIn(BaseModel):
    change: dict
    cost_gbp: Annotated[float, Field(ge=0)]
    lead_days: Annotated[int, Field(ge=0)]
    rationale: str = Field(default="", max_length=500)
    estimated: bool = True


class GapPlanIn(BaseModel):
    actions: list[ActionIn] | None = Field(default=None, max_length=20)


@router.post("/assessments/{assessment_id}/gap-plan")
def gap_plan(assessment_id: int, body: GapPlanIn, profile_id: int = Depends(current_profile)):
    """The cheapest verified set of profile actions that clears the lot's failing mandatory requirements, checked by the rule
    engine in read-only simulations. Give actions to cost your own options; otherwise the model proposes them."""
    _enabled(settings.gap_plan_enabled, "the gap planner")
    from tenderfit.agents import gap
    from tenderfit.llm import default_llm
    with connect() as conn:
        try:
            given = [a.model_dump() for a in body.actions] if body.actions is not None else None
            return gap.plan(conn, profile_id, assessment_id, llm=None if given is not None else default_llm(), actions=given,
                            budget=Budget(cost_cap=settings.simulation_agent_session_usd))
        except SimulationNotFound as e:
            raise HTTPException(404, str(e)) from None
        except SimulationConflict as e:
            raise HTTPException(409, str(e)) from None


@router.post("/verdicts/{verdict_id}/clarification")
def draft_clarification(verdict_id: int, profile_id: int = Depends(current_profile), me: Identity = Depends(current_user)):
    """Draft one neutral question to the buyer for a Needs-confirmation verdict. TenderFit never sends it; a draft that
    would reveal one of your profile values is blocked."""
    _enabled(settings.clarifier_enabled, "the clarification drafter")
    from tenderfit.agents import clarifier
    from tenderfit.llm import default_llm
    with connect() as conn:
        try:
            out = clarifier.draft(conn, verdict_id, profile_id, default_llm(), me.email)
        except LookupError as e:
            raise HTTPException(404, str(e)) from None
        except clarifier.ClarifierError as e:
            raise HTTPException(422, str(e)) from None
        conn.commit()
        return out


@router.get("/verdicts/{verdict_id}/clarification")
def get_clarification(verdict_id: int, profile_id: int = Depends(current_profile)):
    from tenderfit.agents import clarifier
    with connect() as conn:
        found = clarifier.latest(conn, verdict_id, profile_id)
    if not found:
        raise HTTPException(404, "no clarification draft for this verdict")
    return found


@router.post("/profile/proposals/build")
def build_proposals(profile_id: int = Depends(current_profile)):
    """Read the supplier's uploaded files and propose facts. Nothing enters the profile until a person accepts it."""
    _enabled(settings.profile_builder_enabled, "the profile builder")
    from tenderfit.agents import profile_builder
    from tenderfit.llm import default_llm
    with connect() as conn:
        out = profile_builder.build(conn, profile_id, default_llm())
        conn.commit()
        return out


@router.get("/profile/proposals")
def list_proposals(status: str | None = None, profile_id: int = Depends(current_profile)):
    from tenderfit.agents import profile_builder
    with connect() as conn:
        return profile_builder.proposals(conn, profile_id, status)


class ProposalDecision(BaseModel):
    accept: bool
    label: str | None = Field(default=None, max_length=300)
    value: dict | None = None
    valid_until: date | None = None


@router.post("/profile/proposals/{proposal_id}/decide")
def decide_proposal(proposal_id: int, body: ProposalDecision, profile_id: int = Depends(current_profile),
                    me: Identity = Depends(current_user)):
    from tenderfit.agents import profile_builder
    with connect() as conn:
        try:
            out = profile_builder.decide(conn, profile_id, proposal_id, body.accept, me.email, label=body.label,
                                         value=body.value, valid_until=body.valid_until)
        except profiles.ProfileError as e:
            raise HTTPException(422 if "not found" not in str(e) else 404, str(e)) from None
        jobs: list[int] = []
        if out["status"] == "accepted":
            pairs = [(r["lot_id"], profile_id) for r in conn.execute(
                """SELECT DISTINCT lot_id FROM assessment WHERE profile_id = %s AND status = 'done' AND NOT superseded AND NOT shadow""",
                (profile_id,))]
            conn.commit()
            jobs = enqueue_assess(conn, pairs, "proposed fact accepted")
        conn.commit()
        return {**out, "jobs": jobs}


@router.get("/assessments/{assessment_id}/agent-runs")
def agent_runs(assessment_id: int, profile_id: int = Depends(current_profile)):
    """The run tree: which agent started which, what each spent and how it ended."""
    from tenderfit.agents.base import run_tree
    with connect() as conn:
        owned = conn.execute("SELECT 1 FROM assessment WHERE id = %s AND profile_id = %s", (assessment_id, profile_id)).fetchone()
        if not owned:
            raise HTTPException(404, "assessment not found")
        return run_tree(conn, assessment_id)


@router.get("/requirements/{requirement_id}/kg")
def requirement_kg(requirement_id: int, profile_id: int = Depends(current_profile)):
    """The requirement's REQUIRES timeline across notice versions, and its two-hop neighbourhood at the current version.
    Unverified edges are included for transparency and marked; verdicts never read them."""
    from tenderfit.kg.temporal import as_of
    with connect() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        req = conn.execute("""SELECT r.id, r.passage_id, r.version_id, nv.ocid FROM requirement r
            JOIN notice_version nv ON nv.id = r.version_id
            WHERE r.id = %s AND (r.owner_profile_id IS NULL OR r.owner_profile_id = %s)""", (requirement_id, profile_id)).fetchone()
        if not req:
            raise HTTPException(404, "requirement not found")
        versions = conn.execute("""SELECT id, release_id, published_at FROM notice_version WHERE ocid = %s
                                   ORDER BY published_at, release_id""", (req["ocid"],)).fetchall()
        source = {r["edge_id"] for r in conn.execute("SELECT edge_id FROM kg_evidence WHERE passage_id = %s", (req["passage_id"],))}
        timeline = []
        for v in versions:
            for e in as_of(conn, v["id"], profile_id, include_unverified=True):
                if e["type"] == "REQUIRES" and (e["id"] in source or e["supersedes"] in source):
                    timeline.append({"version_id": v["id"], "release_id": v["release_id"], "published_at": v["published_at"],
                                     "edge_id": e["id"], "value": e["target"], "quote": e["quote"], "status": e["status"],
                                     "tier": e["tier"], "supersedes": e["supersedes"]})
        current = as_of(conn, req["version_id"], profile_id, include_unverified=True)
        start = {e["from_node"] for e in current if e["id"] in source}
        frontier, seen, edges = set(start), set(start), []
        for _ in range(2):
            following = set()
            for e in current:
                if e["from_node"] in frontier or e["to_node"] in frontier:
                    edges.append({"id": e["id"], "type": e["type"], "from": e["from_node"], "to": e["to_node"], "status": e["status"],
                                  "tier": e["tier"], "failed_check": e["failed_check"], "quote": e["quote"], "entailment": e["entailment"],
                                  "source": e["source"], "target": e["target"]})
                    following |= {e["from_node"], e["to_node"]}
            frontier = following - seen
            seen |= following
        unique = list({e["id"]: e for e in edges}.values())
        return {"requirement_id": requirement_id, "timeline": timeline, "neighbourhood": unique, "start": sorted(start)}


class MarketQuestion(BaseModel):
    question: str = Field(min_length=3, max_length=500)


@router.get("/market/presets")
def market_presets(profile_id: int = Depends(current_profile)):
    _enabled(settings.market_enabled, "the market screen")
    from tenderfit.market.communities import latest_build
    from tenderfit.market.search import PRESETS
    with connect() as conn:
        build = latest_build(conn)
    return {"presets": list(PRESETS), "build_id": build}


@router.post("/market/ask")
def market_ask(body: MarketQuestion, profile_id: int = Depends(current_profile)):
    """Answer from the public corpus's fact sheets; every number cites a fact-sheet row. It informs only."""
    _enabled(settings.market_enabled, "the market screen")
    from tenderfit.llm import default_llm
    from tenderfit.market.search import global_search
    with connect() as conn:
        out = global_search(conn, body.question, default_llm(), Budget(cost_cap=settings.market_cost_cap_usd)).to_json()
        conn.commit()
    if out["build_id"] is None:
        raise HTTPException(404, "the market corpus has not been built")
    return out


@router.get("/market/fact-sheets/{community_id}")
def market_fact_sheet(community_id: int, profile_id: int = Depends(current_profile)):
    _enabled(settings.market_enabled, "the market screen")
    with connect() as conn:
        c = conn.execute("""SELECT id, build_id, level, parent_id, cardinality(procurements) AS procurements, fact_sheet, summary,
                            summary_status FROM corpus_community WHERE id = %s""", (community_id,)).fetchone()
    if not c:
        raise HTTPException(404, "no such group")
    return c


@router.get("/tenders/{opportunity_id}/market-card")
def get_market_card(opportunity_id: int, profile_id: int = Depends(current_profile)):
    _enabled(settings.market_enabled, "the market card")
    from tenderfit.agents import market_analyst
    with connect() as conn:
        found = market_analyst.latest(conn, opportunity_id, profile_id)
    if not found:
        raise HTTPException(404, "no market card for this tender")
    return found


@router.post("/tenders/{opportunity_id}/market-card")
def make_market_card(opportunity_id: int, profile_id: int = Depends(current_profile)):
    """The Market Analyst's card for this tender. It informs only: no verdict reads it."""
    _enabled(settings.market_enabled, "the market card")
    from tenderfit.agents import market_analyst
    from tenderfit.llm import default_llm
    with connect() as conn:
        try:
            out = market_analyst.card(conn, opportunity_id, profile_id, default_llm())
        except LookupError as e:
            raise HTTPException(404, str(e)) from None
        conn.commit()
    return out
