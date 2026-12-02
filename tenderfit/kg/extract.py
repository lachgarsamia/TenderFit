"""Bounded three-stage extraction. Incomplete passages never close historical graph intervals."""
import hashlib
import json
import logging
import time

from pydantic import ValidationError

from tenderfit.agent.loop import Budget
from tenderfit.config import settings
from tenderfit.kg.ontology import Edge, Edges, Node, Nodes
from tenderfit.kg.temporal import PROMPT_VERSION, ambiguous_labels, document_labels, publish
from tenderfit.llm import PRICES, UNTRUSTED_RULE, LLMError, Usage, log_call, untrusted

log = logging.getLogger(__name__)
MAX_OUTPUT = 2048
MAX_CALLS = 12
SYSTEM = UNTRUSTED_RULE + " Extract only explicitly stated typed entities and relationships. Every edge needs an exact source quote. Never infer equivalence to an unnamed standard."


def extract_passage(conn, passage: dict, llm, budget: Budget, call_count: list[int]) -> tuple[list[Node], list[Edge]] | None:
    by_id: dict[str, Node] = {}
    edges = []
    for stage, schema in (("nodes", Nodes), ("edges", Edges), ("references", Edges)):
        instruction = {"nodes": "Extract nodes only.", "edges": "Extract edges between these nodes, excluding REFERENCES.",
                       "references": "Resolve explicit references only, returning REFERENCES edges between these nodes."}[stage]
        user = instruction + "\nNodes: " + json.dumps([n.model_dump(mode="json") for n in by_id.values()]) + "\n" + untrusted("tender_passage", passage["text"])
        spec = schema.model_json_schema()
        # UTF-8 byte count bounds token count conservatively, including schema and instructions.
        tokens = len((SYSTEM + user + json.dumps(spec)).encode()) + MAX_OUTPUT + 1024
        worst = tokens * max(max(rates) for rates in PRICES.values()) / 1e6
        if (len(user) > 12000 or call_count[0] >= MAX_CALLS or budget.exhausted() or worst > budget.left
                or budget.tokens + tokens > budget.token_cap or time.monotonic() - budget.started + 10 > budget.time_cap):
            log.info("KG extraction stopped before %s: bounded admission", stage)
            return None
        call_count[0] += 1
        refs = {"version_id": passage["version_id"], "passage_id": passage["id"], "profile_id": passage["owner_profile_id"], "stage": stage}
        try:
            answer = llm.json("kg_extract", SYSTEM, user, spec)
        except LLMError as error:
            usage = getattr(error, "usage", Usage(settings.llm_model_extract, tokens, 0))
            log_call(conn, "kg_extract", PROMPT_VERSION, usage, refs, str(error))
            budget.spend(max(worst, usage.cost_usd), tokens)
            return None
        budget.spend(max(worst, answer.usage.cost_usd), tokens)
        try:
            parsed = schema.model_validate(answer.data)
            if stage == "nodes":
                assert isinstance(parsed, Nodes)
                if len({n.id for n in parsed.nodes}) != len(parsed.nodes):
                    raise ValueError("duplicate node IDs")
                by_id = {n.id: n for n in parsed.nodes}
            else:
                assert isinstance(parsed, Edges)
                if any(e.source not in by_id or e.target not in by_id for e in parsed.edges):
                    raise ValueError("edge names an unextracted node")
                if any((e.type == "REFERENCES") != (stage == "references") for e in parsed.edges):
                    raise ValueError("edge belongs to a different extraction stage")
                edges.extend(parsed.edges)
        except (ValidationError, ValueError) as error:
            log_call(conn, "kg_extract", PROMPT_VERSION, answer.usage, refs, str(error))
            return None
        log_call(conn, "kg_extract", PROMPT_VERSION, answer.usage, refs)
    return list(by_id.values()), edges


def prepare(conn, version: int, profile: int, llm, budget: Budget, *, entailment: bool = False) -> dict:
    """Build only visible passages; public/private provenance remains distinct. Does not commit caller work."""
    rows = conn.execute("""SELECT p.id,p.text,p.section,p.ordinal,p.document_id,d.version_id,d.owner_profile_id,nv.ocid,
        coalesce((SELECT min(r.label) FROM document_ref r WHERE r.document_id=d.id),d.filename,'document') AS label
        FROM passage p JOIN document d ON d.id=p.document_id JOIN notice_version nv ON nv.id=d.version_id
        WHERE d.version_id=%s AND d.access IN ('read','partial') AND (d.owner_profile_id IS NULL OR d.owner_profile_id=%s)
        ORDER BY p.id""", (version, profile)).fetchall()
    count, built, reused, incomplete = [0], 0, 0, 0
    labels = document_labels(conn, version)
    ambiguous = ambiguous_labels(conn, version, profile)
    model = None
    if entailment:
        from tenderfit.agents.verifier import nli
        model = nli()
    for p in rows:
        slot = json.dumps([labels[p["document_id"]], p["section"], p["ordinal"]])
        existing = conn.execute("SELECT 1 FROM kg_build WHERE version_id=%s AND slot=%s AND owner_profile_id IS NOT DISTINCT FROM %s",
                                (version, slot, p["owner_profile_id"])).fetchone()
        if existing:
            continue
        digest = hashlib.sha256(p["text"].encode()).hexdigest()
        prior = conn.execute("""SELECT b.version_id FROM kg_build b JOIN notice_version nv ON nv.id=b.version_id
            JOIN notice_version current ON current.id=%s WHERE nv.ocid=current.ocid AND b.slot=%s AND b.content_sha256=%s
            AND b.prompt_version=%s AND b.owner_profile_id IS NOT DISTINCT FROM %s
            AND (nv.published_at,nv.release_id)<(current.published_at,current.release_id)
            ORDER BY nv.published_at DESC,nv.release_id DESC LIMIT 1""", (version, slot, digest, PROMPT_VERSION, p["owner_profile_id"])).fetchone()
        if prior:
            old = conn.execute("""SELECT e.*,a.attrs AS a,b.attrs AS b FROM kg_edge e
                JOIN kg_node a ON a.id=e.from_node JOIN kg_node b ON b.id=e.to_node
                JOIN kg_evidence ev ON ev.edge_id=e.id WHERE ev.version_id=%s AND e.slot=%s
                AND e.owner_profile_id IS NOT DISTINCT FROM %s ORDER BY e.id""", (prior["version_id"], slot, p["owner_profile_id"])).fetchall()
            nodes = {str(e[key]): Node.model_validate({**e[attr], "id": str(e[key])}) for e in old for key, attr in (("from_node", "a"), ("to_node", "b"))}
            edges = [Edge(type=e["type"], source=str(e["from_node"]), target=str(e["to_node"]), quote=e["quote"]) for e in old]
            publish(conn, version, p["id"], slot, list(nodes.values()), edges, p["owner_profile_id"], ambiguous=ambiguous, nli=model)
            reused += 1
            continue
        proposal = extract_passage(conn, p, llm, budget, count)
        if proposal is None:
            incomplete += 1
            continue
        publish(conn, version, p["id"], slot, *proposal, p["owner_profile_id"], ambiguous=ambiguous, nli=model)
        built += 1
    return {"built": built, "reused": reused, "incomplete": incomplete, "calls": count[0]}
