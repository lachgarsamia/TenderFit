"""Market Analyst (spec 5.7): a short card on the tender page about procurements like this one.

Tools are its permission set: global_search, fact_sheet and similar_procurements, and write_card to finish. It writes
market_card only. The card informs: no verdict, rule or assessment reads it. Every point must cite fact-sheet rows the agent
has seen, and every number in a point must appear in a cited row; other points are dropped before the card is stored."""
from psycopg.types.json import Jsonb

from tenderfit.agent.loop import Budget, _obj
from tenderfit.agents.base import AgentSpec, finish_run, run, start_run, step_logger
from tenderfit.config import settings
from tenderfit.db import Conn, must
from tenderfit.llm import LLM, UNTRUSTED_RULE, log_call
from tenderfit.market.communities import latest_build
from tenderfit.market.search import global_search, row_index, supported

VERSION = "market-analyst-v1"
MAX_POINTS = 5
_POINT = {"type": "object", "additionalProperties": False, "required": ["text", "rows"],
          "properties": {"text": {"type": "string"}, "rows": {"type": "array", "items": {"type": "string"}}}}
TOOLS = (
    {"name": "similar_procurements", "description": "Fact sheets of the corpus groups that contain this tender or share its CPV codes.",
     "input_schema": _obj({})},
    {"name": "fact_sheet", "description": "The fact sheet of one corpus group, by id.", "input_schema": _obj({"community_id": {"type": "integer"}})},
    {"name": "global_search", "description": "Ask a question across the whole corpus; the answer cites fact-sheet rows.",
     "input_schema": _obj({"question": {"type": "string"}})},
    {"name": "write_card", "description": "Finish: up to five short points, each citing the fact-sheet row ids it relies on.",
     "input_schema": _obj({"points": {"type": "array", "items": _POINT}})},
)
SYSTEM = f"""You write a short market card for a supplier looking at one UK public tender: who buys this kind of work, how
competitive it is, what is usually asked for. Use only fact-sheet rows your tools return, cite their ids (for example "12:r3"),
and copy numbers exactly. Do not judge whether the supplier is eligible and do not advise on bidding. Finish with write_card.
{UNTRUSTED_RULE}"""


class Tools:
    def __init__(self, conn: Conn, build_id: int, ocid: str, cpv: list[str], llm: LLM, budget: Budget):
        self.conn, self.build_id, self.ocid, self.cpv, self.llm, self.budget = conn, build_id, ocid, cpv, llm, budget
        self.rows: dict[str, dict] = {}

    def _sheet(self, c: dict) -> dict:
        self.rows.update(row_index([c]))
        return {"community_id": c["id"], "level": c["level"], "procurements": len(c["procurements"]),
                "rows": [{**r, "id": f"{c['id']}:{r['id']}"} for r in c["fact_sheet"]], "summary": c["summary"]}

    def similar_procurements(self) -> dict:
        found = self.conn.execute("""SELECT * FROM corpus_community WHERE build_id = %s AND %s = ANY(procurements)
                                     ORDER BY level DESC, id LIMIT 2""", (self.build_id, self.ocid)).fetchall()
        if not found and self.cpv:
            found = self.conn.execute("""SELECT c.* FROM corpus_community c JOIN corpus_node n ON n.id = ANY(c.members)
                WHERE c.build_id = %s AND n.type = 'CPV' AND n.key = ANY(%s) GROUP BY c.id ORDER BY c.level DESC, count(*) DESC, c.id
                LIMIT 2""", (self.build_id, self.cpv)).fetchall()
        return {"groups": [self._sheet(c) for c in found]} if found else {"groups": [], "note": "no similar procurements in the corpus"}

    def fact_sheet(self, community_id: int) -> dict:
        c = self.conn.execute("SELECT * FROM corpus_community WHERE id = %s AND build_id = %s", (community_id, self.build_id)).fetchone()
        return self._sheet(c) if c else {"error": "no such group"}

    def global_search(self, question: str) -> dict:
        a = global_search(self.conn, question, self.llm, self.budget, focus=[self.ocid], build_id=self.build_id)
        self.rows.update(a.rows)
        return {"answer": a.answer, "rows": a.rows}


def card(conn: Conn, opportunity_id: int, profile_id: int, llm: LLM, budget: Budget | None = None) -> dict:
    """Write and store a card for this tender. Caller commits. LookupError when there is no tender or no corpus."""
    opp = conn.execute("SELECT id, ocid, cpv_codes FROM opportunity WHERE id = %s", (opportunity_id,)).fetchone()
    if not opp:
        raise LookupError("tender not found")
    build_id = latest_build(conn)
    if build_id is None:
        raise LookupError("the market corpus has not been built")
    budget = budget or Budget(cost_cap=settings.market_cost_cap_usd)
    tools = Tools(conn, build_id, opp["ocid"], list(opp["cpv_codes"]), llm, budget)
    run_id = start_run(conn, "market_analyst", profile=profile_id)
    spec = AgentSpec("market_analyst", SYSTEM, TOOLS, frozenset({"write_card"}), 6, budget, frozenset({"market_card"}))
    outcome = run(spec, [{"role": "user", "content": f"Write the market card for tender {opp['ocid']}."}], llm, budget,
                  dispatch=lambda name, **kw: getattr(tools, name)(**kw),
                  finish=lambda call: list(call.input.get("points", [])),
                  log_step=step_logger(conn, run_id, None, None),
                  log_model=lambda u: log_call(conn, "market_analyst", VERSION, u, {"run_id": run_id, "opportunity_id": opportunity_id}),
                  nudge="Use a tool. Finish with write_card.")
    points, dropped = [], 0
    if outcome.kind == "final":
        for p in outcome.value[:MAX_POINTS]:
            if supported(p, tools.rows):
                points.append({"text": str(p["text"]).strip(), "rows": [r for r in p["rows"] if r in tools.rows]})
            else:
                dropped += 1
    cited = {r for p in points for r in p["rows"]}
    body = {"points": points, "rows": {k: v for k, v in tools.rows.items() if k in cited}, "dropped": dropped,
            "status": "ok" if outcome.kind == "final" else outcome.kind, "reason": outcome.reason}
    finish_run(conn, run_id, "done" if outcome.kind == "final" else ("budget" if outcome.kind == "budget" else "failed"),
               budget.cost, budget.tokens, {"points": len(points), "dropped": dropped, "refused_tools": outcome.refused})
    row = must(conn.execute("""INSERT INTO market_card (opportunity_id, profile_id, build_id, run_id, card) VALUES (%s, %s, %s, %s, %s)
                               RETURNING id, created_at""", (opportunity_id, profile_id, build_id, run_id, Jsonb(body))).fetchone())
    return {"id": row["id"], "build_id": build_id, "created_at": row["created_at"], **body}


def latest(conn: Conn, opportunity_id: int, profile_id: int) -> dict | None:
    row = conn.execute("""SELECT id, build_id, card, created_at FROM market_card WHERE opportunity_id = %s AND profile_id = %s
                          ORDER BY created_at DESC, id DESC LIMIT 1""", (opportunity_id, profile_id)).fetchone()
    return {"id": row["id"], "build_id": row["build_id"], "created_at": row["created_at"], **row["card"]} if row else None
