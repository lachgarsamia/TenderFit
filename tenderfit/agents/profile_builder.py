"""Profile Builder: reads a supplier's own uploaded files and proposes typed profile facts with quotes.

It writes profile_fact_proposal only. A person accepts (or edits and accepts) each proposal; only then does a fact enter
the profile, through the same service and evidence checks as a fact typed by hand. A proposal is stored only if its quote
is in the file, every number and the expiry it claims appear in that quote, and the existing evidence checks find no
mismatch (supplier name, policy type, amount, expiry)."""
import json
from datetime import date

from psycopg.types.json import Jsonb

from tenderfit.agent.loop import Budget
from tenderfit.agents.base import AgentSpec, finish_run, start_run, step_logger
from tenderfit.agents.base import run as run_loop
from tenderfit.db import Conn, must
from tenderfit.documents.text import normalise, quote_ok
from tenderfit.extraction.validate import numbers_in, same_digits
from tenderfit.llm import LLM, UNTRUSTED_RULE, log_call, untrusted
from tenderfit.profile import service as profiles
from tenderfit.profile.verify import parse_expiry, verify_fact_evidence

VERSION = "profile-builder-v1"
MAX_TOOL_CALLS = 12


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "additionalProperties": False, "properties": props, "required": required or list(props)}


TOOLS = (
    {"name": "list_files", "description": "List the supplier's uploaded evidence files.", "input_schema": _obj({})},
    {"name": "read_file_passages", "description": "Return the text of one file, page by page.",
     "input_schema": _obj({"file_id": {"type": "integer"}})},
    {"name": "propose_fact", "description": "Propose one typed profile fact. quote must be copied exactly from the page and must "
                                            "contain every number and the expiry date the fact states.",
     "input_schema": _obj({"attribute": {"type": "string"}, "label": {"type": "string"}, "value": {"type": "object"},
                           "valid_until": {"anyOf": [{"type": "string"}, {"type": "null"}]}, "quote": {"type": "string"},
                           "file_id": {"type": "integer"}, "page": {"type": "integer"}})},
    {"name": "finish", "description": "Stop: every fact the files state has been proposed.", "input_schema": _obj({})},
)
SYSTEM = f"""You read a supplier's own company documents (insurance schedules, certificates, past contracts) and propose typed
facts for their profile. Propose only what a document states explicitly, with an exact quote. Never infer amounts, dates or
standards. A person reviews every proposal; nothing you propose is used until they accept it.

{UNTRUSTED_RULE}

Fact kinds: insurance (value: type, amount_gbp), certificate (value: standard), experience, capacity, region, product,
service, registration, test_report, financial. Use ISO dates (YYYY-MM-DD) for valid_until. Finish with finish."""


class Tools:
    def __init__(self, conn: Conn, profile_id: int, run_id: int, today: date):
        self.conn, self.profile_id, self.run_id, self.today = conn, profile_id, run_id, today
        self.proposed: list[int] = []
        self.rejected: list[dict] = []

    def list_files(self) -> dict:
        rows = self.conn.execute("""SELECT id, kind, filename, page_count FROM evidence_file WHERE profile_id = %s ORDER BY id""",
                                 (self.profile_id,)).fetchall()
        return {"files": rows}

    def _pages(self, file_id: int) -> list[dict] | None:
        owned = self.conn.execute("SELECT 1 FROM evidence_file WHERE id = %s AND profile_id = %s", (file_id, self.profile_id)).fetchone()
        if not owned:
            return None
        return self.conn.execute("SELECT page, text FROM evidence_page WHERE evidence_file_id = %s ORDER BY page", (file_id,)).fetchall()

    def read_file_passages(self, file_id: int) -> dict:
        pages = self._pages(file_id)
        if pages is None:
            return {"error": "that file is not one of this supplier's"}
        return {"pages": [{"page": p["page"], "text": untrusted("evidence", p["text"][:4000], file=file_id, page=p["page"])} for p in pages]}

    def propose_fact(self, attribute: str, label: str, value: dict, valid_until: str | None, quote: str, file_id: int, page: int) -> dict:
        pages = self._pages(file_id)
        if pages is None:
            return self._reject("that file is not one of this supplier's")
        text = next((p["text"] for p in pages if p["page"] == page), None)
        if text is None:
            return self._reject("no such page in that file")
        try:
            label, value = profiles.clean_fact(attribute, label, value)
            until = date.fromisoformat(valid_until) if valid_until else None
        except (profiles.ProfileError, ValueError) as e:
            return self._reject(f"invalid fact: {e}")
        if not quote_ok(quote, text) or not same_digits(quote, text):  # a fuzzy match must not let a changed number through
            return self._reject("the quote is not in that page")
        stated = numbers_in(quote)
        for key, v in value.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v) not in stated:
                return self._reject(f"{key} = {v} does not appear in the quote")
            if isinstance(v, str) and key in ("standard", "code", "product") and normalise(v) not in normalise(quote):
                return self._reject(f"{key} {v!r} does not appear in the quote")
        if until and until.isoformat() not in quote and parse_expiry(quote) != until:
            return self._reject("the expiry date does not appear in the quote")
        name = must(self.conn.execute("SELECT name FROM business_profile WHERE id = %s", (self.profile_id,)).fetchone())["name"]
        result = verify_fact_evidence({"attribute": attribute, "label": label, "value": value, "valid_until": until}, name,
                                      [p["text"] for p in pages], True, self.today, until)
        if result["mismatch"]:
            return self._reject("the file contradicts this fact", result["checks"])
        pid = must(self.conn.execute(
            """INSERT INTO profile_fact_proposal (profile_id, run_id, evidence_file_id, page, attribute, label, value, valid_until,
                                                  quote, checks) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (self.profile_id, self.run_id, file_id, page, attribute, label, Jsonb(value), until, quote,
             Jsonb(json.loads(json.dumps(result["checks"], default=str))))).fetchone())["id"]
        self.proposed.append(pid)
        return {"proposal_id": pid, "level": result["level"]}

    def _reject(self, why: str, checks: dict | None = None) -> dict:
        self.rejected.append({"reason": why})
        return {"error": f"proposal rejected: {why}", **({"checks": json.loads(json.dumps(checks, default=str))} if checks else {})}


SPEC = AgentSpec("profile_builder", SYSTEM, TOOLS, frozenset({"finish"}), MAX_TOOL_CALLS)


def build(conn: Conn, profile_id: int, llm: LLM, budget: Budget | None = None, today: date | None = None) -> dict:
    """Run once over the supplier's files. Caller commits."""
    budget = budget or Budget()
    run_id = start_run(conn, "profile_builder", profile=profile_id)
    tools = Tools(conn, profile_id, run_id, today or date.today())
    files = tools.list_files()["files"]
    user = f"The supplier has {len(files)} uploaded file(s). List them, read each, and propose the facts they state."
    outcome = run_loop(SPEC, [{"role": "user", "content": user}], llm, budget,
                       dispatch=lambda name, **kw: getattr(tools, name)(**kw), finish=lambda call: None,
                       log_step=step_logger(conn, run_id, None, None),
                       log_model=lambda u: log_call(conn, "profile_builder", VERSION, u, {"profile_id": profile_id, "run_id": run_id}),
                       nudge="Use a tool. Finish with finish.")
    result = {"run_id": run_id, "proposals": tools.proposed, "rejected": tools.rejected, "stopped": outcome.kind,
              "reason": outcome.reason, "refused_tools": outcome.refused}
    finish_run(conn, run_id, "done" if outcome.kind == "final" else "budget" if outcome.kind in ("budget", "exhausted") else "failed",
               budget.cost, budget.tokens, result)
    return result


def proposals(conn: Conn, profile_id: int, status: str | None = None) -> list[dict]:
    return conn.execute("""SELECT p.*, e.filename FROM profile_fact_proposal p JOIN evidence_file e ON e.id = p.evidence_file_id
                           WHERE p.profile_id = %s AND (%s::text IS NULL OR p.status = %s) ORDER BY p.id""",
                        (profile_id, status, status)).fetchall()


def decide(conn: Conn, profile_id: int, proposal_id: int, accept: bool, user: str, *, label: str | None = None,
           value: dict | None = None, valid_until: date | None = None) -> dict:
    """A person's decision. Accepting creates a declared fact and links the quoted page through the existing evidence
    checks, which alone can make it document-backed. Edits replace the proposed values before that check."""
    p = conn.execute("SELECT * FROM profile_fact_proposal WHERE id = %s AND profile_id = %s FOR UPDATE",
                     (proposal_id, profile_id)).fetchone()
    if not p:
        raise profiles.ProfileError("proposal not found")
    if p["status"] != "proposed":
        raise profiles.ProfileError(f"this proposal was already {p['status']}")
    if not accept:
        conn.execute("""UPDATE profile_fact_proposal SET status = 'rejected', decided_by = %s, decided_at = now() WHERE id = %s""",
                     (user, proposal_id))
        return {"status": "rejected"}
    fact_id = profiles.add_declared_fact(conn, profile_id, p["attribute"], label or p["label"], value or p["value"], "declared",
                                         valid_until or p["valid_until"])
    backed = profiles.link_support(conn, fact_id, p["evidence_file_id"], p["page"], p["quote"])
    conn.execute("""UPDATE profile_fact_proposal SET status = 'accepted', fact_id = %s, decided_by = %s, decided_at = now()
                    WHERE id = %s""", (fact_id, user, proposal_id))
    return {"status": "accepted", "fact_id": fact_id, "document_backed": backed,
            "edited": bool(label or value or valid_until)}
