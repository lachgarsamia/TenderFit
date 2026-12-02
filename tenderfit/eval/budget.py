"""The evaluation's spending guard. No paid call happens unless a command gets --live AND EVAL_BUDGET_USD > 0.

BudgetGuard wraps the live model only (RecordedLLM(path, live=BudgetGuard(...))), so replayed responses cost nothing and are
never counted. Before each live call it bounds that call's worst case: input tokens over-estimated at one token per three
characters, plus the request's maximum output, at the model's list price. If the bound would take cumulative spend past the
budget, it raises BudgetStop instead of calling, so the budget is never exceeded. The runner catches BudgetStop and writes
a partial report marked "stopped at budget"."""
import json
import os
from dataclasses import dataclass, field

from tenderfit.llm import LLM, PRICES, JsonResult, LLMError, ToolTurn, _model

CHARS_PER_TOKEN = 3            # deliberately low: more tokens than the real tokenizer gives, so the bound is conservative
JSON_MAX_OUTPUT = 16000        # AnthropicLLM.json's max_tokens (2048 for kg_extract)
TOOL_MAX_OUTPUT = 16000        # AnthropicLLM.tool_turn's default max_tokens


class BudgetStop(LLMError):
    """Raised instead of a call that could take spend past EVAL_BUDGET_USD."""


def budget_usd() -> float:
    try:
        return max(0.0, float(os.environ.get("EVAL_BUDGET_USD", "0") or 0))
    except ValueError:
        return 0.0


def require_budget(live: bool) -> float:
    """The budget a --live run may spend; refuses --live with no budget, so a paid call always needs both."""
    b = budget_usd()
    if live and b <= 0:
        raise SystemExit("--live needs EVAL_BUDGET_USD > 0 (it defaults to 0); set it only after the dry run")
    return b if live else 0.0


def worst_case_usd(role: str, text: str, max_output: int) -> float:
    i, o, _ = PRICES.get(_model(role), (0.0, 0.0, 0.0))
    return (len(text) / CHARS_PER_TOKEN * i + max_output * o) / 1e6


@dataclass
class BudgetGuard:
    live: LLM
    limit: float
    spent: float = 0.0
    calls: int = 0
    stopped: bool = False
    by_role: dict = field(default_factory=dict)

    def _admit(self, role: str, text: str, max_output: int) -> None:
        bound = worst_case_usd(role, text, max_output)
        if self.stopped or self.spent + bound > self.limit:
            self.stopped = True
            raise BudgetStop(f"stopped at budget: ${self.spent:.4f} spent of ${self.limit:.2f}; the next {role} call could cost "
                             f"up to ${bound:.4f}")

    def _book(self, role: str, cost: float) -> None:
        self.spent += cost
        self.calls += 1
        self.by_role[role] = round(self.by_role.get(role, 0.0) + cost, 6)

    def json(self, role: str, system: str, user: str, schema: dict) -> JsonResult:
        self._admit(role, system + user + json.dumps(schema), 2048 if role == "kg_extract" else JSON_MAX_OUTPUT)
        res = self.live.json(role, system, user, schema)
        self._book(role, res.usage.cost_usd)
        return res

    def tool_turn(self, role: str, system: str, messages: list[dict], tools: list[dict], **call_options) -> ToolTurn:
        self._admit(role, system + json.dumps(messages, default=str) + json.dumps(tools), call_options.get("max_tokens") or TOOL_MAX_OUTPUT)
        t = (self.live.tool_turn(role, system, messages, tools, **call_options) if call_options  # type: ignore[call-arg]
             else self.live.tool_turn(role, system, messages, tools))
        self._book(role, t.usage.cost_usd)
        return t

    def summary(self) -> dict:
        return {"limit_usd": self.limit, "spent_usd": round(self.spent, 6), "live_calls": self.calls, "stopped_at_budget": self.stopped,
                "by_role": self.by_role}
