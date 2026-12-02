"""Clarification Drafter (spec 5.6): one neutral, specific question to the buyer for a Needs-confirmation verdict.

Tools are its permission set: read_verdict, read_section, read_deadlines, and draft_question to finish. It writes
clarification_draft only; a person copies the text and sends it, TenderFit never contacts a buyer.

Leak check: the draft must not reveal the supplier's private facts. Every value in the supplier's profile (numbers, dates,
codes, names) that appears in the draft is a leak unless the same value is already public in the tender text the draft
is about. A leaking draft is stored as blocked and its text is never shown."""
import json
import re

from tenderfit.agent.loop import Budget, _obj
from tenderfit.agents.base import AgentSpec, finish_run, run, start_run, step_logger
from tenderfit.config import settings
from tenderfit.db import Conn, must
from tenderfit.documents.text import normalise
from tenderfit.extraction.validate import numbers_in
from tenderfit.llm import LLM, UNTRUSTED_RULE, log_call, untrusted

VERSION = "clarifier-v1"
MAX_CHARS = 1200
TOOLS = (
    {"name": "read_verdict", "description": "The requirement, its quoted wording and why it needs confirmation.", "input_schema": _obj({})},
    {"name": "read_section", "description": "The text of one passage of this tender, by id.", "input_schema": _obj({"passage_id": {"type": "integer"}})},
    {"name": "read_deadlines", "description": "The clarification and submission deadlines.", "input_schema": _obj({})},
    {"name": "draft_question", "description": "Finish: the question to the buyer, and the passage id it is about.",
     "input_schema": _obj({"text": {"type": "string"}, "cited_passage_id": {"type": "integer"}})},
)
SYSTEM = f"""You draft one clarification question a supplier could send to the buyer of a UK public tender. Be neutral and
specific: name the document and clause, say exactly what is unclear, and ask one answerable question. Never mention the
supplier's own circumstances, figures, certificates, names or numbers: the question goes to the buyer and may be published to
every bidder. Do not argue or advocate. Finish with draft_question. {UNTRUSTED_RULE}"""


def private_values(conn: Conn, profile_id: int) -> set[str]:
    """Every leaf value in the supplier's facts, plus fact expiry dates, as strings."""
    out: set[str] = set()

    def leaves(v):
        if isinstance(v, dict):
            for x in v.values():
                leaves(x)
        elif isinstance(v, list):
            for x in v:
                leaves(x)
        elif isinstance(v, bool) or v is None:
            return
        else:
            out.add(str(v))
    for r in conn.execute("SELECT value, valid_until FROM profile_fact WHERE profile_id = %s", (profile_id,)):
        leaves(r["value"])
        if r["valid_until"]:
            out.add(r["valid_until"].isoformat())
    name = conn.execute("SELECT name FROM business_profile WHERE id = %s", (profile_id,)).fetchone()
    if name:
        out.add(name["name"])
    return out


def leaks(text: str, private: set[str], public: str) -> list[str]:
    """Private values the draft states that the public tender text does not."""
    found = []
    draft_numbers, public_numbers = numbers_in(text), numbers_in(public)
    draft_norm, public_norm = normalise(text), normalise(public)
    for value in sorted(private):
        try:
            number = float(value.replace(",", ""))
        except ValueError:
            number = None
        if number is not None:
            if number in draft_numbers and number not in public_numbers and number not in (0, 1):
                found.append(value)
            continue
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            if value in text and value not in public:
                found.append(value)
            continue
        v = normalise(value)
        if len(v) >= 4 and v in draft_norm and v not in public_norm:
            found.append(value)
    return found


class Tools:
    def __init__(self, conn: Conn, verdict: dict, profile_id: int):
        self.conn, self.v, self.profile_id = conn, verdict, profile_id
        self.seen: dict[int, str] = {}

    def read_verdict(self) -> dict:
        self.seen[self.v["passage_id"]] = self.v["passage_text"]
        return {"requirement": untrusted("tender_passage", self.v["statement"], id=self.v["passage_id"]),
                "quote": untrusted("tender_passage", self.v["quote"], id=self.v["passage_id"]),
                "document": self.v["document"], "section": self.v["section"], "page": self.v["page"],
                "status": self.v["status"], "why_unclear": self.v["escalate_reason"] or self.v["reason"]}

    def read_section(self, passage_id: int) -> dict:
        row = self.conn.execute("""SELECT p.id, p.text, p.section, p.page, coalesce(d.filename, 'document') document FROM passage p
            JOIN document d ON d.id = p.document_id WHERE p.id = %s AND d.version_id = %s
            AND (d.owner_profile_id IS NULL OR d.owner_profile_id = %s)""", (passage_id, self.v["version_id"], self.profile_id)).fetchone()
        if not row:
            return {"error": "no such passage in this tender"}
        self.seen[row["id"]] = row["text"]
        return {"document": row["document"], "section": row["section"], "page": row["page"],
                "text": untrusted("tender_passage", row["text"], id=row["id"])}

    def read_deadlines(self) -> dict:
        return deadlines(self.conn, self.v["version_id"], self.profile_id)


def deadlines(conn: Conn, version_id: int, profile_id: int) -> dict:
    """The clarification (enquiry period) and submission deadlines from the notice, and any verified KG Deadline node."""
    row = must(conn.execute("""SELECT r.payload, v.fields, v.ocid FROM notice_version v JOIN raw_release r ON r.id = v.raw_release_id
                               WHERE v.id = %s""", (version_id,)).fetchone())
    tender = json.loads(row["payload"]).get("tender", {})
    kg = [r["attrs"] for r in conn.execute("""SELECT DISTINCT n.attrs FROM kg_node n JOIN kg_edge e ON e.to_node = n.id
        WHERE n.ocid = %s AND n.type = 'Deadline' AND e.status = 'verified' AND e.invalidated_at IS NULL
        AND (n.owner_profile_id IS NULL OR n.owner_profile_id = %s)""", (row["ocid"], profile_id))]
    return {"clarification": (tender.get("enquiryPeriod") or {}).get("endDate"), "submission": row["fields"].get("deadline"),
            "graph": [{"label": a.get("label"), "date": a.get("date")} for a in kg]}


def _verdict(conn: Conn, verdict_id: int, profile_id: int) -> dict | None:
    return conn.execute("""SELECT v.id, v.status, v.reason, v.escalate_reason, v.assessment_id, r.id AS requirement_id,
            r.statement, r.quote, r.section, r.page, r.passage_id, r.version_id, p.text AS passage_text,
            coalesce(d.filename, 'document') AS document
        FROM verdict v JOIN assessment a ON a.id = v.assessment_id JOIN requirement r ON r.id = v.requirement_id
        JOIN passage p ON p.id = r.passage_id JOIN document d ON d.id = p.document_id
        WHERE v.id = %s AND a.profile_id = %s""", (verdict_id, profile_id)).fetchone()


class ClarifierError(ValueError):
    pass


def draft(conn: Conn, verdict_id: int, profile_id: int, llm: LLM, user: str, budget: Budget | None = None) -> dict:
    """Draft and store one question. Caller commits."""
    v = _verdict(conn, verdict_id, profile_id)
    if not v:
        raise LookupError("verdict not found")
    if v["status"] != "needs_confirmation":
        raise ClarifierError("a clarification question is drafted only for a requirement that needs confirmation")
    budget = budget or Budget(cost_cap=settings.clarifier_cost_cap_usd)
    tools = Tools(conn, v, profile_id)
    run_id = start_run(conn, "clarifier", assessment=v["assessment_id"], requirement=v["requirement_id"], profile=profile_id)
    spec = AgentSpec("clarifier", SYSTEM, TOOLS, frozenset({"draft_question"}), 6, budget, frozenset({"clarification_draft"}))
    found = deadlines(conn, v["version_id"], profile_id)

    def finish(call):
        return {"text": str(call.input.get("text", "")).strip(), "cited": call.input.get("cited_passage_id")}

    outcome = run(spec, [{"role": "user", "content": "Draft the clarification question for this requirement."}], llm, budget,
                  dispatch=lambda name, **kw: getattr(tools, name)(**kw), finish=finish,
                  log_step=step_logger(conn, run_id, v["assessment_id"], v["requirement_id"]),
                  log_model=lambda u: log_call(conn, "clarifier", VERSION, u, {"assessment_id": v["assessment_id"], "run_id": run_id}),
                  nudge="Use a tool. Finish with draft_question.")
    status, text, reason, cited = "failed", None, None, None
    if outcome.kind != "final":
        reason = f"no draft: {outcome.reason or outcome.kind}"
    else:
        text, cited = outcome.value["text"][:MAX_CHARS], outcome.value["cited"]
        if cited not in tools.seen:
            cited = v["passage_id"]  # a draft may only point at a passage it read; default to the requirement's own
        public = " ".join([v["statement"], v["quote"], *tools.seen.values(), json.dumps(found)])
        leaked = leaks(text, private_values(conn, profile_id), public)
        if not text:
            reason = "the model returned an empty question"
            text = None
        elif leaked:
            status, reason, text = "blocked", f"the draft would reveal {len(leaked)} of your private profile values", None
        else:
            status = "draft"
    run_status = "failed" if status == "failed" else ("budget" if outcome.kind == "budget" else "done")
    finish_run(conn, run_id, run_status, budget.cost, budget.tokens,
               {"status": status, "refused_tools": outcome.refused, "reason": reason})
    deadline = found["clarification"]
    row = must(conn.execute("""INSERT INTO clarification_draft (verdict_id, assessment_id, requirement_id, profile_id, run_id, status, text,
            cited_passage_id, clarification_deadline, blocked_reason, created_by)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
                           (verdict_id, v["assessment_id"], v["requirement_id"], profile_id, run_id, status, text,
                            cited if status == "draft" else None, deadline, reason if status != "draft" else None, user)).fetchone())
    return out(conn, row)


def out(conn: Conn, row: dict) -> dict:
    cited = None
    if row["cited_passage_id"]:
        p = conn.execute("""SELECT p.section, p.page, coalesce(d.filename, 'document') document FROM passage p
                            JOIN document d ON d.id = p.document_id WHERE p.id = %s""", (row["cited_passage_id"],)).fetchone()
        cited = {"passage_id": row["cited_passage_id"], **p} if p else None
    return {"id": row["id"], "verdict_id": row["verdict_id"], "status": row["status"], "text": row["text"], "cited": cited,
            "clarification_deadline": row["clarification_deadline"], "reason": row["blocked_reason"], "created_at": row["created_at"]}


def latest(conn: Conn, verdict_id: int, profile_id: int) -> dict | None:
    row = conn.execute("""SELECT * FROM clarification_draft WHERE verdict_id = %s AND profile_id = %s
                          ORDER BY created_at DESC, id DESC LIMIT 1""", (verdict_id, profile_id)).fetchone()
    return out(conn, row) if row else None

