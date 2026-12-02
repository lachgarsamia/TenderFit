"""The orchestrator (arm B8, spec 5.2). Routing is code: only requirements the pipeline marked uncertain are ever
dispatched (never a rule-settled one), mandatory requirements go first, and the shares never exceed the lot budget left.
Within those rules the model may choose the order and the budget shares; an invalid plan falls back to the fixed split
(mandatory weight 2, optional 1). Verdicts are still written by the pipeline after guard().

Sub-agents run inline by default. With the team_queue setting each one is a `team_subagent` job on the Postgres queue,
so several run in parallel; a sub-agent that fails or does not finish in time leaves its requirement with the
retrieval-pipeline verdict, and a crash of the whole run leaves the previous assessment current."""
import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date

from psycopg.types.json import Jsonb

from tenderfit.agent.loop import Budget
from tenderfit.config import settings
from tenderfit.db import Conn, must
from tenderfit.llm import LLM, UNTRUSTED_RULE, LLMError, untrusted

PLAN_VERSION = "team-plan-v1"
PLAN_SYSTEM = ("You plan how to spend an investigation budget across tender requirements a retrieval pipeline could not settle. "
               "Return the order to investigate them and each one's share of the budget (fractions that sum to at most 1). "
               "Use only the ids you are given. Prefer requirements whose outcome decides eligibility. " + UNTRUSTED_RULE)
PLAN_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["order", "shares"], "properties": {
    "order": {"type": "array", "items": {"type": "integer"}},
    "shares": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["id", "share"],
                                          "properties": {"id": {"type": "integer"}, "share": {"type": "number"}}}}}}


@dataclass
class Task:
    requirement_id: int
    mandatory: bool
    category: str = ""
    statement: str = ""
    escalate: list[str] = field(default_factory=list)


@dataclass
class Plan:
    order: list[int]
    budgets: dict[int, float]
    source: str                 # "model" or "fixed"
    note: str = ""


def fixed_split(tasks: list[Task], left: float) -> Plan:
    """The fallback: mandatory first, budget split by weight (mandatory 2, optional 1)."""
    order = [t.requirement_id for t in sorted(tasks, key=lambda t: not t.mandatory)]
    weight = {t.requirement_id: 2 if t.mandatory else 1 for t in tasks}
    total = sum(weight.values()) or 1
    return Plan(order, {i: max(0.0, left) * w / total for i, w in weight.items()}, "fixed")


def validate(data: dict, tasks: list[Task], left: float) -> Plan:
    """Enforce the policy on a model plan. Raises ValueError when it cannot be repaired by reordering alone."""
    ids = {t.requirement_id for t in tasks}
    order = [int(x) for x in data.get("order", [])]
    if len(order) != len(set(order)) or set(order) != ids:
        raise ValueError("the order must list every uncertain requirement exactly once, and nothing else")
    shares: dict[int, float] = {}
    for s in data.get("shares", []):
        rid, share = int(s["id"]), float(s["share"])
        if rid not in ids or rid in shares:
            raise ValueError(f"share for a requirement that is not uncertain, or twice: {rid}")
        if not 0 <= share <= 1:
            raise ValueError("a share must be between 0 and 1")
        shares[rid] = share
    if sum(shares.values()) > 1 + 1e-9:
        raise ValueError("shares exceed the lot budget")
    mandatory = {t.requirement_id for t in tasks if t.mandatory}
    order = [i for i in order if i in mandatory] + [i for i in order if i not in mandatory]  # mandatory first, always
    return Plan(order, {i: max(0.0, left) * shares.get(i, 0.0) for i in order}, "model")


def plan(llm: LLM | None, tasks: list[Task], budget: Budget) -> tuple[Plan, float, int]:
    """Ask the model for a plan when one is wanted and affordable; returns the plan and the planning cost and tokens."""
    if llm is None or not tasks:
        return fixed_split(tasks, budget.left), 0.0, 0
    user = "Budget left (USD): {:.4f}\n\n{}".format(budget.left, "\n".join(
        untrusted("requirement", f"{t.statement}", id=t.requirement_id, mandatory=str(t.mandatory).lower(),
                  category=t.category) + f"\nEscalated because: {'; '.join(t.escalate) or 'not stated'}" for t in tasks))
    try:
        answer = llm.json("team_plan", PLAN_SYSTEM, user, PLAN_SCHEMA)
    except (LLMError, ValueError, KeyError) as e:
        p = fixed_split(tasks, budget.left)
        p.note = f"planner unavailable: {e}"
        return p, 0.0, 0
    cost, tokens = answer.usage.cost_usd, answer.usage.input_tokens + answer.usage.output_tokens
    left = budget.left - cost
    try:
        return validate(answer.data, tasks, left), cost, tokens
    except (ValueError, KeyError, TypeError) as e:
        p = fixed_split(tasks, left)
        p.note = f"model plan rejected: {e}"
        return p, cost, tokens


def to_json(d) -> dict:
    return json.loads(json.dumps(asdict(d), default=str))


def from_json(raw: dict):
    from tenderfit.assessment.pipeline import Decision
    raw = dict(raw)
    raw["citations"] = [tuple(c) for c in raw.get("citations", [])]
    return Decision(**raw)


@dataclass
class Outcome:
    decision: object | None     # the investigator's guarded Decision, or None when it failed or timed out
    read_docs: list[int]
    cost: float
    tokens: int
    error: str | None = None


def sub_budget(usd: float, budget: Budget) -> Budget:
    return Budget(cost_cap=max(0.0, usd), token_cap=max(0, budget.token_cap - budget.tokens),
                  time_cap=max(0.0, budget.time_cap - (time.monotonic() - budget.started)))


def _record(conn: Conn, row: int, out: Outcome) -> None:
    if out.decision is not None:
        conn.execute("""UPDATE team_dispatch SET status = 'done', decision = %s, finished_at = now() WHERE id = %s""",
                     (Jsonb({"decision": to_json(out.decision), "read_docs": out.read_docs, "cost": out.cost, "tokens": out.tokens}), row))
    else:
        conn.execute("UPDATE team_dispatch SET status = 'failed', error = %s, finished_at = now() WHERE id = %s", (out.error, row))


def investigate(conn: Conn, row: dict, req: dict, facts, ctx, llm: LLM, budget: Budget, emb=None, rr=None) -> Outcome:
    from tenderfit.agent.loop import run_agent
    b2 = row["b2"]
    try:
        d, tools = run_agent(conn, row["assessment_id"], row["version_id"], req, facts, ctx, llm, budget, b2["reason"], b2["escalate"],
                             emb, rr, profile_id=row["profile_id"], parent_run=row["orchestrator_run"])
    except Exception as e:  # noqa: BLE001 - a sub-agent's failure must never take the assessment with it
        return Outcome(None, [], budget.cost, budget.tokens, f"{type(e).__name__}: {e}"[:500])
    return Outcome(d, sorted(tools.read_docs), budget.cost, budget.tokens)


class Inline:
    """Runs each sub-agent in this process, in plan order."""

    def __init__(self, llm: LLM, emb=None, rr=None):
        self.llm, self.emb, self.rr = llm, emb, rr

    def run(self, conn: Conn, rows: list[dict], reqs: dict[int, dict], facts, ctx, budget: Budget) -> dict[int, Outcome]:
        out = {}
        for row in rows:
            sub = sub_budget(row["budget_usd"], budget)
            out[row["requirement_id"]] = result = investigate(conn, row, reqs[row["requirement_id"]], facts, ctx, self.llm, sub, self.emb, self.rr)
            _record(conn, row["id"], result)
        return out


DRAIN: Callable[[], None] | None = None  # tests set this to run queued sub-agent jobs while the orchestrator waits


class Queued:
    """Enqueues one team_subagent job per sub-agent and waits for all of them, up to the lot's time cap.
    `drain`, when given, is called while waiting (tests run the worker's handler through it)."""

    def __init__(self, payload: dict, drain: Callable[[], None] | None = None, poll_s: float = 0.5):
        self.payload, self.drain, self.poll_s = payload, drain or DRAIN, poll_s

    def run(self, conn: Conn, rows: list[dict], reqs: dict[int, dict], facts, ctx, budget: Budget) -> dict[int, Outcome]:
        from tenderfit.jobs import queue
        for row in rows:
            job = queue.enqueue(conn, "team_subagent", {**self.payload, "dispatch_id": row["id"],
                                                        "token_cap": max(0, budget.token_cap - budget.tokens)}, max_attempts=1)
            conn.execute("UPDATE team_dispatch SET job_id = %s WHERE id = %s", (job, row["id"]))
        conn.commit()  # workers must see the dispatch rows and the orchestrator run
        deadline = time.monotonic() + max(1.0, budget.time_cap - (time.monotonic() - budget.started))
        ids = [r["id"] for r in rows]
        while True:
            if self.drain:
                self.drain()
            open_ = must(conn.execute("SELECT count(*) n FROM team_dispatch WHERE id = ANY(%s) AND status IN ('queued', 'running')",
                                      (ids,)).fetchone())["n"]
            conn.commit()
            if not open_ or time.monotonic() >= deadline:
                break
            time.sleep(self.poll_s)
        conn.execute("""UPDATE team_dispatch SET status = 'timed_out', finished_at = now(), error = 'not finished within the lot time cap'
                        WHERE id = ANY(%s) AND status IN ('queued', 'running')""", (ids,))
        out = {}
        for r in conn.execute("SELECT * FROM team_dispatch WHERE id = ANY(%s) ORDER BY position", (ids,)).fetchall():
            if r["status"] == "done" and r["decision"]:
                body = r["decision"]
                out[r["requirement_id"]] = Outcome(from_json(body["decision"]), body["read_docs"], body["cost"], body["tokens"])
            else:
                out[r["requirement_id"]] = Outcome(None, [], 0.0, 0, r["error"] or r["status"])
        conn.commit()
        return out


def run_subagent(conn: Conn, payload: dict, llm: LLM | None = None, emb=None, rr=None) -> dict:
    """Worker handler for a team_subagent job. Rebuilds the requirement's context from the database, runs the
    investigator with the budget the orchestrator gave it, and stores the guarded decision on the dispatch row."""
    from tenderfit.assessment.pipeline import load_facts, lot_context
    row = conn.execute("""UPDATE team_dispatch SET status = 'running' WHERE id = %s AND status = 'queued' RETURNING *""",
                       (payload["dispatch_id"],)).fetchone()
    conn.commit()
    if not row:
        return {"skipped": "dispatch is no longer waiting"}
    req = must(conn.execute("SELECT * FROM requirement WHERE id = %s", (row["requirement_id"],)).fetchone())
    _, ctx = lot_context(conn, payload["lot_id"], date.fromisoformat(payload["today"]), payload.get("snapshot"), frozen=payload.get("frozen", False))
    facts = load_facts(conn, row["profile_id"], payload["lot_id"], payload["version_id"])
    if llm is None:
        from tenderfit.llm import default_llm
        llm = default_llm()
    budget = Budget(cost_cap=float(row["budget_usd"]), token_cap=payload.get("token_cap", settings.lot_token_cap))
    task = {**row, "version_id": payload["version_id"], "b2": payload["b2"][str(row["requirement_id"])]}
    out = investigate(conn, task, req, facts, ctx, llm, budget, emb, rr)
    _record(conn, row["id"], out)
    conn.commit()
    return {"dispatch_id": row["id"], "status": "done" if out.decision is not None else "failed"}
