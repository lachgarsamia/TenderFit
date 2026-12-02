"""Global search over the corpus communities (spec 4.4): map-reduce, with every number tied to a fact-sheet row.

Map: each relevant community answers from its own fact sheet (and summary, if one passed the checker) with points that cite
row ids. Reduce: the surviving points are merged into a short answer whose sentences cite the same ids. After each stage a
checker drops every point or sentence that states a number not found in the rows it cites, or that cites no row. With no
model, the answer is the matching fact-sheet rows themselves. Market answers inform only; no verdict reads them."""
import json
import re
from dataclasses import dataclass, field

from tenderfit.agent.loop import Budget
from tenderfit.db import Conn, must
from tenderfit.documents.text import normalise
from tenderfit.extraction.validate import numbers_in
from tenderfit.llm import LLM, UNTRUSTED_RULE, LLMError, log_call, untrusted
from tenderfit.market.communities import ensure_summary, latest_build

VERSION = "market-search-v1"
MAX_COMMUNITIES = 6
PRESETS = (
    {"id": "buyers", "question": "Which buyers publish the most procurements in my sectors, and who usually wins them?"},
    {"id": "competition", "question": "How competitive are procurements like these: how many bids, and how often do SMEs win?"},
    {"id": "requirements", "question": "Which requirements, such as turnover thresholds or standards, do these buyers ask for most often?"},
)
_POINTS = {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["text", "rows"],
                                      "properties": {"text": {"type": "string"}, "rows": {"type": "array", "items": {"type": "string"}}}}}
MAP_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["points"], "properties": {"points": _POINTS}}
REDUCE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["answer"], "properties": {"answer": _POINTS}}
MAP_SYSTEM = f"""You answer a supplier's question about UK public procurement using one group's fact sheet only. Return up to
three short points. Each point cites the ids of the fact-sheet rows it relies on (for example "12:r3"). Every number you write
must appear in a row you cite, exactly; do not compute totals, shares or differences. If the fact sheet does not help, return
no points. {UNTRUSTED_RULE}"""
REDUCE_SYSTEM = f"""You merge points from several groups into a short answer of at most five sentences. Each sentence cites the
row ids it relies on, copied from the points. Every number must appear in a cited row, exactly; do not compute new numbers.
{UNTRUSTED_RULE}"""


@dataclass
class Answer:
    question: str
    build_id: int | None
    answer: list[dict]
    rows: dict[str, dict]
    dropped: int = 0
    communities: list[int] = field(default_factory=list)
    mode: str = "model"

    def to_json(self) -> dict:
        return {"question": self.question, "build_id": self.build_id, "answer": self.answer, "rows": self.rows,
                "dropped": self.dropped, "communities": self.communities, "mode": self.mode}


def row_index(communities: list[dict]) -> dict[str, dict]:
    return {f"{c['id']}:{r['id']}": {**r, "community": c["id"]} for c in communities for r in c["fact_sheet"]}


def supported(point: dict, rows: dict[str, dict]) -> bool:
    """A point stands only if it cites at least one known row and every number it states is in a cited row."""
    cited = [rows[r] for r in point.get("rows", []) if r in rows]
    if not cited or not str(point.get("text", "")).strip():
        return False
    allowed = numbers_in(json.dumps([[r["label"], r["value"]] for r in cited]))
    return all(n in allowed for n in numbers_in(point["text"]))


def _terms(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", normalise(text))}


def relevant(conn: Conn, build_id: int, question: str, focus: list[str] | None = None, limit: int = MAX_COMMUNITIES) -> list[dict]:
    """Finer communities first; those holding a focus procurement first of all, then by word overlap with the question."""
    rows = conn.execute("""SELECT * FROM corpus_community WHERE build_id = %s ORDER BY level DESC, id""", (build_id,)).fetchall()
    has_fine = {r["parent_id"] for r in rows if r["level"] == 1}
    pool = [r for r in rows if r["level"] == 1 or r["id"] not in has_fine]
    q = _terms(question)
    focus_set = set(focus or [])

    def score(c: dict) -> tuple:
        words = _terms(" ".join(f"{r['measure']} {r['label']}" for r in c["fact_sheet"]) + " " + (c["summary"] or ""))
        return (-len(focus_set & set(c["procurements"])), -len(q & words), -len(c["procurements"]), c["id"])
    return sorted(pool, key=score)[:limit]


def global_search(conn: Conn, question: str, llm: LLM | None, budget: Budget, *, focus: list[str] | None = None,
                  build_id: int | None = None) -> Answer:
    build_id = build_id or latest_build(conn)
    if build_id is None:
        return Answer(question, None, [], {}, mode="no_corpus")
    communities = relevant(conn, build_id, question, focus)
    if llm is None:
        rows = row_index(communities)
        answer = [{"text": f"{r['label']}: {r['value']:g}" if isinstance(r["value"], float) else f"{r['label']}: {r['value']}", "rows": [k]}
                  for k, r in rows.items() if r["measure"] != "procurements"][:12]
        cited = {p["rows"][0] for p in answer}
        return Answer(question, build_id, answer, {k: v for k, v in rows.items() if k in cited}, communities=[c["id"] for c in communities], mode="fact_sheets")
    if must(conn.execute("SELECT lazy FROM corpus_build WHERE id = %s", (build_id,)).fetchone())["lazy"]:
        communities = [ensure_summary(conn, c, llm, budget) for c in communities]
    rows = row_index(communities)
    points, dropped = [], 0
    for c in communities:
        if budget.exhausted():
            break
        sheet = [{**r, "id": f"{c['id']}:{r['id']}"} for r in c["fact_sheet"]]
        user = (f"Question: {question}\n\nFact sheet:\n" + untrusted("fact_sheet", json.dumps(sheet, ensure_ascii=False))
                + (f"\n\nSummary:\n{untrusted('fact_sheet', c['summary'])}" if c["summary"] else ""))
        try:
            res = llm.json("market_map", MAP_SYSTEM, user, MAP_SCHEMA)
        except LLMError:
            continue
        budget.spend(res.usage.cost_usd, res.usage.input_tokens + res.usage.output_tokens)
        log_call(conn, "market_map", VERSION, res.usage, {"community": c["id"]})
        for p in res.data.get("points", []):
            if supported(p, rows):
                points.append(p)
            else:
                dropped += 1
    if not points:
        return Answer(question, build_id, [], rows, dropped, [c["id"] for c in communities])
    answer = points
    if len(points) > 1 and not budget.exhausted():
        try:
            res = llm.json("market_reduce", REDUCE_SYSTEM, f"Question: {question}\n\nPoints:\n"
                           + untrusted("fact_sheet", json.dumps(points, ensure_ascii=False)), REDUCE_SCHEMA)
            budget.spend(res.usage.cost_usd, res.usage.input_tokens + res.usage.output_tokens)
            log_call(conn, "market_reduce", VERSION, res.usage, {"points": len(points)})
            merged = [p for p in res.data.get("answer", []) if supported(p, rows)]
            dropped += len(res.data.get("answer", [])) - len(merged)
            answer = merged or points
        except LLMError:
            pass
    cited = {r for p in answer for r in p["rows"]}
    return Answer(question, build_id, [{"text": p["text"], "rows": [r for r in p["rows"] if r in rows]} for p in answer],
                  {k: v for k, v in rows.items() if k in cited}, dropped, [c["id"] for c in communities])
