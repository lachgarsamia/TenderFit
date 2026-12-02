"""Free dry run: what a paid run on tenderbench-synth would cost, before anyone sets EVAL_BUDGET_USD.

    python -m tenderfit.eval dry-run eval/datasets/tenderbench-synth --split development --packs 2 \
        --configs B1,B3,VersionRAG,B6,B7,B8 --models claude-opus-5-5,claude-sonnet-5-5

No model is called. The dry run imports the chosen development packs into the evaluation database, prepares whatever
document text is on disk, and runs the real extraction prompt builder against a meter that records each request and
answers with an empty requirement list. That gives the measured part: extraction input characters for the text that
is locally available. Everything downstream needs requirements, which need a paid extraction, so it is projected from
assumptions printed next to the numbers. Two figures per arm and model:

  ceiling   what the code allows: per assessment, the lot cost cap plus one call's worst case (BudgetGuard's bound),
            plus extraction at three characters a token and the maximum output per call. A run cannot cost more
            than this unless settings change.
  expected  the ceiling's structure with the stated assumptions (requirements per lot, share reaching the model,
            tokens per call). A projection, not a measurement.
"""
import json
from dataclasses import dataclass, field
from pathlib import Path

from tenderfit.config import settings
from tenderfit.eval.budget import CHARS_PER_TOKEN, JSON_MAX_OUTPUT
from tenderfit.llm import PRICES, JsonResult, LLMError, ToolTurn, Usage

ARMS_WITH_AGENT = {"B4", "B5", "B5-full", "B8"}
ARMS_WITH_KG = {"B6", "B6-entail", "B7", "B8"}
PROFILES_PER_LOT = 3

ASSUMPTIONS = {
    "requirements_per_lot": 17,          # midpoint of the 10-25 the selection prefers
    "share_reaching_model": 0.5,         # the rest are settled by the rule engine without a call
    "verdict_input_tokens": 6000,        # requirement, retrieved passages, facts, instructions
    "verdict_output_tokens": 800,
    "extract_output_share": 0.25,        # output tokens as a share of extraction input
    "document_chars_per_pack": 120000,   # about 40 pages of tender documents not yet on disk
    "kg_calls_per_assessment": 12,       # the KG extractor's own call limit (kg/extract.py MAX_CALLS)
    "kg_input_tokens": 2000,
    "kg_output_tokens": 1000,
    "agent_turns_per_assessment": 8,     # tool turns of the agent or team, per assessment
    "agent_input_tokens": 8000,
    "agent_output_tokens": 600,
}


@dataclass
class MeterLLM:
    """Records every request a pipeline step makes and answers without calling a model."""
    model: str
    requests: list[dict] = field(default_factory=list)

    def json(self, role: str, system: str, user: str, schema: dict) -> JsonResult:
        self.requests.append({"role": role, "chars": len(system) + len(user) + len(json.dumps(schema))})
        if role != "extract":
            raise LLMError("dry run: no model call")
        return JsonResult({"requirements": []}, Usage(self.model))

    def tool_turn(self, role: str, system: str, messages: list[dict], tools: list[dict], **_) -> ToolTurn:
        raise LLMError("dry run: no model call")


def measure(dataset: Path, notices: list[dict]) -> dict[str, dict]:
    """Extraction request characters per pack, for the text on disk (notice fields plus any hand-downloaded documents)."""
    from tenderfit.db import connect, must
    from tenderfit.eval.run import _import, _prepare_documents, fresh_db
    from tenderfit.extraction.extract import extract_version
    url = fresh_db()
    settings.document_dir = str(dataset.parent.parent / "work" / dataset.name / "documents")
    out = {}
    with connect(url) as conn:
        for n in notices:
            meter = MeterLLM(settings.llm_model_extract)
            release = json.loads((dataset / n["releases"][0]).read_text())
            _import(conn, release)
            vid = must(conn.execute("SELECT current_version_id v FROM opportunity WHERE ocid = %s", (release["ocid"],)).fetchone())["v"]
            _prepare_documents(conn, vid, dataset, n)
            extract_version(conn, vid, meter)
            docs = must(conn.execute("""SELECT count(*) n, coalesce(sum(length(p.text)), 0) chars FROM passage p
                                        JOIN document d ON d.id = p.document_id WHERE d.version_id = %s""", (vid,)).fetchone())
            local_docs = sum(1 for _ in n.get("documents", {}))
            out[n["id"]] = {"extract_calls": len(meter.requests), "extract_chars": sum(r["chars"] for r in meter.requests),
                            "passages": docs["n"], "passage_chars": int(docs["chars"]), "documents_on_disk": local_docs}
    return out


def _price(model: str) -> tuple[float, float]:
    i, o, _ = PRICES[model]
    return i / 1e6, o / 1e6


def project(packs: list[dict], measured: dict[str, dict], arms: list[str], models: list[str], a: dict = ASSUMPTIONS) -> dict:
    """Projected cost of running every arm on `packs`, per arm and model. Extraction is paid once per pack and model:
    identical requests are replayed from the shared recording by every later arm."""
    ext_chars = [m["extract_chars"] for m in measured.values()] or [0]
    notice_chars = sum(ext_chars) / len(ext_chars)
    out: dict = {}
    for model in models:
        pi, po = _price(model)
        one_call_ceiling = JSON_MAX_OUTPUT * po + 100000 * pi  # one call past the cap: 100k input tokens, maximum output
        lots = sum(len(p.get("lot_regions") or {"1": []}) for p in packs)
        assessments = lots * PROFILES_PER_LOT
        chars = notice_chars + a["document_chars_per_pack"]
        ext_ceiling = len(packs) * (chars / CHARS_PER_TOKEN * pi + max(1, chars / 30000) * JSON_MAX_OUTPUT * po)
        ext_expected = len(packs) * (chars / 4 * pi + chars / 4 * a["extract_output_share"] * po)
        row: dict = {"packs": len(packs), "lots": lots, "assessments_per_arm": assessments,
                     "extraction": {"ceiling_usd": round(ext_ceiling, 2), "expected_usd": round(ext_expected, 2)}, "arms": {}}
        for arm in arms:
            verdict = a["requirements_per_lot"] * a["share_reaching_model"] * (a["verdict_input_tokens"] * pi + a["verdict_output_tokens"] * po)
            kg = 0.0
            if arm in ARMS_WITH_KG:
                kg = a["kg_calls_per_assessment"] * (a["kg_input_tokens"] * pi + a["kg_output_tokens"] * po)
            agent = a["agent_turns_per_assessment"] * (a["agent_input_tokens"] * pi + a["agent_output_tokens"] * po) \
                if arm in ARMS_WITH_AGENT else 0.0
            per_assessment = min(settings.lot_cost_cap_usd, verdict + kg + agent)
            row["arms"][arm] = {"expected_usd": round(assessments * per_assessment, 2),
                                "ceiling_usd": round(assessments * (settings.lot_cost_cap_usd + one_call_ceiling), 2),
                                "expected_per_assessment_usd": round(per_assessment, 4)}
        row["total_expected_usd"] = round(row["extraction"]["expected_usd"] + sum(v["expected_usd"] for v in row["arms"].values()), 2)
        row["total_ceiling_usd"] = round(row["extraction"]["ceiling_usd"] + sum(v["ceiling_usd"] for v in row["arms"].values()), 2)
        out[model] = row
    return out


def report(dataset: Path, measured: dict, projection: dict, split_used: str, test_packs: int) -> str:
    lines = ["# Dry run: projected cost of the synthetic-supplier evaluation", "",
             "**REAL tenders, SYNTHETIC suppliers. No model was called and nothing was spent.** Extraction request sizes "
             f"are measured on the text on disk for {len(measured)} {split_used} packs; every other number is a projection "
             "from the assumptions listed below, not a measurement.", "",
             "## Measured (no model call)", "", "| Pack | Extraction requests | Request characters | Passages | Documents on disk |",
             "| --- | --- | --- | --- | --- |"]
    for k, v in measured.items():
        lines.append(f"| {k} | {v['extract_calls']} | {v['extract_chars']:,} | {v['passages']} | {v['documents_on_disk']} |")
    lines += ["", f"## Projected full test split ({test_packs} packs, every lot, 3 synthetic suppliers per lot)", ""]
    for model, row in projection.items():
        lines += [f"### {model}", "", f"{row['lots']} lots, {row['assessments_per_arm']} assessments per arm. Extraction once "
                  f"per pack: expected ${row['extraction']['expected_usd']:.2f}, ceiling ${row['extraction']['ceiling_usd']:.2f}.", "",
                  "| Arm | Expected (USD) | Ceiling (USD) | Expected per assessment |", "| --- | --- | --- | --- |"]
        for arm, v in row["arms"].items():
            lines.append(f"| {arm} | {v['expected_usd']:.2f} | {v['ceiling_usd']:.2f} | {v['expected_per_assessment_usd']:.4f} |")
        lines += [f"| **all arms + extraction** | **{row['total_expected_usd']:.2f}** | **{row['total_ceiling_usd']:.2f}** | |", ""]
    lines += ["## Assumptions behind \"expected\"", ""] + [f"- `{k}` = {v}" for k, v in ASSUMPTIONS.items()] + [
        "", "The ceiling uses the per-assessment cost cap (`lot_cost_cap_usd` = "
        f"{settings.lot_cost_cap_usd}) plus one call at its worst-case bound, and extraction at three characters a token with "
        "the maximum output per call. Lots without requirements are not assessed, so both figures count every lot as an upper "
        "bound. Whatever the projection, the BudgetGuard stops the run before EVAL_BUDGET_USD is exceeded."]
    return "\n".join(lines) + "\n"
