"""One bounded tool loop shared by every agent. An agent's tool list is its permission set: a call to any other tool is
refused, logged, and returned to the model as an error. Agents propose; rules, the guard, solvers and people decide.

The loop is the investigator's, generalised: the same Budget, the same "budget reached; not guessed" stop, the same
logging of every model call and every step. Tender and evidence text reaching the model must already be wrapped with
untrusted() by the tools that return it."""
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from psycopg.types.json import Jsonb

from tenderfit.agent.loop import Budget
from tenderfit.db import Conn, must
from tenderfit.llm import LLM, LLMError, ToolCall, Usage

ROLES = ("orchestrator", "investigator", "profile_builder", "gap_strategist", "verifier", "clarifier", "market_analyst")


@dataclass(frozen=True)
class AgentSpec:
    role: str
    system_prompt: str
    tools: tuple[dict, ...]
    finish: frozenset[str]
    max_tool_calls: int
    budget: Budget | None = None
    allowed_writes: frozenset[str] = frozenset()

    def __post_init__(self):
        if self.role not in ROLES:
            raise ValueError(f"unknown agent role {self.role}")
        names = {t["name"] for t in self.tools}
        if not self.finish <= names:
            raise ValueError("finishing tools must be in the tool list")

    @property
    def tool_names(self) -> frozenset[str]:
        return frozenset(t["name"] for t in self.tools)


@dataclass
class Outcome:
    """kind: final (a finishing tool returned `value`), budget (`reason` says which cap), error (the model failed),
    exhausted (the loop ended without a finishing call)."""
    kind: str
    value: Any = None
    reason: str = ""
    calls: int = 0
    refused: list[str] = field(default_factory=list)


StepLog = Callable[[int, str, dict, dict, Usage | None], None]


def run(spec: AgentSpec, messages: list[dict], llm: LLM, budget: Budget, *, dispatch: Callable[..., dict],
        finish: Callable[[ToolCall], Any], log_step: StepLog, log_model: Callable[[Usage], None],
        nudge: str = "Use a tool.") -> Outcome:
    """Run until a finishing tool is called or a cap is reached. dispatch(name, **input) runs a permitted tool;
    finish(call) turns a finishing call into the agent's result (and is where guard() runs)."""
    calls, refused = 0, list[str]()
    tools = list(spec.tools)
    for _ in range(spec.max_tool_calls + 2):
        if (why := budget.exhausted()) or calls >= spec.max_tool_calls:
            return Outcome("budget", reason=why or "tool-call limit", calls=calls, refused=refused)
        try:
            turn = llm.tool_turn(spec.role if spec.role != "investigator" else "agent", spec.system_prompt, messages, tools)
        except LLMError as e:
            return Outcome("error", reason=str(e), calls=calls, refused=refused)
        budget.spend(turn.usage.cost_usd, turn.usage.input_tokens + turn.usage.output_tokens)
        log_model(turn.usage)
        messages.append({"role": "assistant", "content": turn.raw_content})
        if not turn.calls:
            messages.append({"role": "user", "content": nudge})
            continue
        results = []
        for i, call in enumerate(turn.calls):
            usage = turn.usage if i == 0 else None
            calls += 1
            if call.name in spec.finish:
                value = finish(call)
                log_step(calls, call.name, call.input, {"final": True}, usage)
                return Outcome("final", value=value, calls=calls, refused=refused)
            if call.name not in spec.tool_names:
                refused.append(call.name)
                out: dict = {"error": f"tool {call.name} is not permitted for the {spec.role}"}
            else:
                try:
                    out = dispatch(call.name, **call.input)
                except TypeError as e:
                    out = {"error": f"bad arguments: {e}"}
            log_step(calls, call.name, call.input, out, usage)
            results.append({"type": "tool_result", "tool_use_id": call.id, "content": json.dumps(out, default=str),
                            **({"is_error": True} if "error" in out else {})})
        messages.append({"role": "user", "content": results})
    return Outcome("exhausted", reason="no final answer", calls=calls, refused=refused)


def start_run(conn: Conn, role: str, *, parent: int | None = None, assessment: int | None = None,
              requirement: int | None = None, profile: int | None = None) -> int:
    return must(conn.execute(
        """INSERT INTO agent_run (parent_run_id, role, assessment_id, requirement_id, profile_id)
           VALUES (%s, %s, %s, %s, %s) RETURNING id""", (parent, role, assessment, requirement, profile)).fetchone())["id"]


def finish_run(conn: Conn, run_id: int, status: str, cost: float, tokens: int, outcome: dict) -> None:
    conn.execute("""UPDATE agent_run SET status = %s, cost_usd = %s, tokens = %s, finished_at = clock_timestamp(), outcome = %s
                    WHERE id = %s""", (status, cost, tokens, Jsonb(json.loads(json.dumps(outcome, default=str))), run_id))


def step_logger(conn: Conn, run_id: int | None, assessment: int | None, requirement: int | None) -> StepLog:
    def log(step: int, tool: str, inp: dict, out: dict, usage: Usage | None) -> None:
        conn.execute(
            """INSERT INTO agent_step (run_id, assessment_id, requirement_id, step, tool, input, output, input_tokens, output_tokens, cost_usd)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (run_id, assessment, requirement, step, tool, Jsonb(inp), Jsonb(json.loads(json.dumps(out, default=str))),
             usage.input_tokens if usage else 0, usage.output_tokens if usage else 0, usage.cost_usd if usage else 0))
    return log


def run_tree(conn: Conn, assessment: int) -> list[dict]:
    """Every run for an assessment with its parent, so a reviewer can see which agent started which."""
    return conn.execute("""SELECT id, parent_run_id, role, requirement_id, status, cost_usd, tokens, started_at, finished_at, outcome
                           FROM agent_run WHERE assessment_id = %s ORDER BY id""", (assessment,)).fetchall()
