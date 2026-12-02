"""The corpus graph, its communities and their fact sheets (spec 4.2-4.3).

Nodes and edges come from structured notice fields and award records, so they need no model and no verification.
RequirementPattern edges come only from public, verified Phase 1a REQUIRES edges. Communities are hierarchical Leiden
(igraph + leidenalg, optional extra `market`), two levels, with a fixed seed. Each community gets a fact sheet computed in
SQL; the model may then write a short summary from that fact sheet only. A checker requires every number in the summary to
appear in the fact sheet; a failing summary is regenerated once and otherwise dropped, leaving the fact sheet alone.
With lazy=True no summary is written at build time (the LazyGraphRAG comparison): a query summarises what it touches."""
import json
from collections import Counter

from psycopg.types.json import Jsonb

from tenderfit.agent.loop import Budget
from tenderfit.db import Conn, must
from tenderfit.documents.text import normalise
from tenderfit.extraction.validate import numbers_in
from tenderfit.llm import LLM, UNTRUSTED_RULE, LLMError, log_call, untrusted

VERSION = "market-summary-v1"
SEED, RESOLUTION, TOP = 42, 1.0, 5
SUMMARY_SYSTEM = f"""You summarise one group of UK public procurements for a supplier, in at most four sentences, using only
the fact sheet you are given. Every number you write must appear in the fact sheet exactly as given; do not compute shares,
totals or differences. {UNTRUSTED_RULE}"""
SUMMARY_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["summary"], "properties": {"summary": {"type": "string"}}}


def _pattern(target: dict) -> str | None:
    """A normalised requirement such as 'Threshold >= 5000000 gbp' or 'Standard iso 9001'."""
    t = target.get("type")
    a = target.get("attrs") or {}
    if t == "Threshold" and a.get("quantity") is not None:
        return f"{a.get('label') or 'threshold'} {a.get('comparator') or ''} {a['quantity']:g} {a.get('unit') or ''}".strip()
    if t == "Standard" and a.get("code"):
        return f"standard {a['code']}"
    if t == "Certificate" and a.get("label"):
        return f"certificate {a['label']}"
    return None


def graph_rows(conn: Conn) -> tuple[dict[tuple[str, str], str], set[tuple[str, tuple[str, str], tuple[str, str]]]]:
    """(type, key) -> label, and typed edges between (type, key) pairs, from public data only."""
    nodes: dict[tuple[str, str], str] = {}
    edges: set = set()

    def node(t: str, key: str, label: str) -> tuple[str, str]:
        nodes.setdefault((t, key), label)
        return (t, key)

    latest = conn.execute("""SELECT DISTINCT ON (ocid) ocid, fields FROM notice_version ORDER BY ocid, published_at DESC, release_id DESC""").fetchall()
    for v in latest:
        f = v["fields"]
        p = node("Procurement", v["ocid"], str(f.get("title") or v["ocid"]))
        if f.get("buyer_id"):
            edges.add(("PUBLISHED", node("Buyer", f["buyer_id"], str(f.get("buyer_name") or f["buyer_id"])), p))
        for c in f.get("cpv") or []:
            edges.add(("CLASSIFIED_AS", p, node("CPV", c, c)))
        for r in f.get("regions") or []:
            edges.add(("LOCATED_IN", p, node("Region", r, r)))
    for a in conn.execute("SELECT * FROM award_record ORDER BY id"):
        p = node("Procurement", a["ocid"], nodes.get(("Procurement", a["ocid"])) or a["ocid"])
        if a["buyer_id"]:
            edges.add(("PUBLISHED", node("Buyer", a["buyer_id"], a["buyer_name"] or a["buyer_id"]), p))
        for c in a["cpv"]:
            edges.add(("CLASSIFIED_AS", p, node("CPV", c, c)))
        for r in a["regions"]:
            edges.add(("LOCATED_IN", p, node("Region", r, r)))
        if a["supplier_id"] or a["supplier_name"]:
            key = a["supplier_id"] or normalise(a["supplier_name"])
            edges.add(("AWARDED_TO", p, node("Supplier", key, a["supplier_name"] or key)))
    for e in conn.execute("""SELECT e.ocid, t.type, t.attrs FROM kg_edge e JOIN kg_node t ON t.id = e.to_node
            WHERE e.type = 'REQUIRES' AND e.status = 'verified' AND e.invalidated_at IS NULL AND e.valid_to_version IS NULL
            AND e.owner_profile_id IS NULL AND t.owner_profile_id IS NULL ORDER BY e.id"""):
        if (pattern := _pattern(e)) is not None:
            p = node("Procurement", e["ocid"], nodes.get(("Procurement", e["ocid"])) or e["ocid"])
            edges.add(("ASKED_FOR", p, node("RequirementPattern", normalise(pattern), pattern)))
    return nodes, edges


def leiden(n: int, pairs: list[tuple[int, int]], seed: int = SEED, resolution: float = RESOLUTION) -> list[int]:
    """Community of each vertex 0..n-1 (deterministic for a fixed seed)."""
    import igraph as ig
    import leidenalg
    g = ig.Graph(n=n, edges=pairs, directed=False)
    part = leidenalg.find_partition(g, leidenalg.RBConfigurationVertexPartition, resolution_parameter=resolution, seed=seed)
    return list(part.membership)


def fact_sheet(conn: Conn, ocids: list[str]) -> list[dict]:
    """Rows of counts, medians and top lists for a set of procurements, all computed in SQL. Each row has a stable id."""
    rows: list[dict] = []

    def add(measure: str, label: str, value) -> None:
        if value is None:
            return
        rows.append({"id": f"r{len(rows) + 1}", "measure": measure, "label": label, "value": float(value) if not isinstance(value, int) else value})
    add("procurements", "procurements in this group", len(ocids))
    latest = """(SELECT DISTINCT ON (ocid) ocid, fields FROM notice_version WHERE ocid = ANY(%(o)s) ORDER BY ocid, published_at DESC, release_id DESC) v"""
    for r in conn.execute(f"""SELECT fields->>'buyer_name' AS label, count(*) n FROM {latest} WHERE fields->>'buyer_name' IS NOT NULL
                              GROUP BY 1 ORDER BY n DESC, 1 LIMIT {TOP}""", {"o": ocids}):
        add("procurements by buyer", r["label"], r["n"])
    for r in conn.execute(f"""SELECT c AS label, count(DISTINCT v.ocid) n FROM {latest}, jsonb_array_elements_text(v.fields->'cpv') c
                              GROUP BY 1 ORDER BY n DESC, 1 LIMIT {TOP}""", {"o": ocids}):
        add("procurements by CPV code", r["label"], r["n"])
    for r in conn.execute(f"""SELECT c AS label, count(DISTINCT v.ocid) n FROM {latest}, jsonb_array_elements_text(v.fields->'regions') c
                              GROUP BY 1 ORDER BY n DESC, 1 LIMIT {TOP}""", {"o": ocids}):
        add("procurements by region", r["label"], r["n"])
    a = must(conn.execute("""SELECT count(*) n, count(DISTINCT ocid) procs,
            percentile_cont(0.5) WITHIN GROUP (ORDER BY awarded_value) median_value,
            percentile_cont(0.5) WITHIN GROUP (ORDER BY bids) median_bids, count(bids) bids_known,
            count(*) FILTER (WHERE supplier_sme) sme, count(supplier_sme) sme_known
        FROM award_record WHERE ocid = ANY(%s)""", (ocids,)).fetchone())
    add("awards", "awards recorded", a["n"])
    add("awarded procurements", "procurements with an award", a["procs"])
    if a["median_value"] is not None:
        add("median awarded value", "median awarded value (GBP)", round(a["median_value"], 2))
    if a["bids_known"]:
        add("median bids", f"median number of bids, where stated ({a['bids_known']} awards)", a["median_bids"])
        add("awards with bids stated", "awards stating the number of bids", a["bids_known"])
    if a["sme_known"]:
        add("awards to SMEs", f"awards to SMEs, of {a['sme_known']} with supplier size stated", a["sme"])
    for r in conn.execute(f"""SELECT supplier_name AS label, count(*) n FROM award_record WHERE ocid = ANY(%s) AND supplier_name IS NOT NULL
                              GROUP BY 1 ORDER BY n DESC, 1 LIMIT {TOP}""", (ocids,)):
        add("awards by winning supplier", r["label"], r["n"])
    patterns: Counter[str] = Counter()
    for r in conn.execute("""SELECT DISTINCT e.ocid, t.type, t.attrs FROM kg_edge e JOIN kg_node t ON t.id = e.to_node
            WHERE e.ocid = ANY(%s) AND e.type = 'REQUIRES' AND e.status = 'verified' AND e.invalidated_at IS NULL
            AND e.valid_to_version IS NULL AND e.owner_profile_id IS NULL AND t.owner_profile_id IS NULL""", (ocids,)):
        if (p := _pattern(r)) is not None:
            patterns[p] += 1
    for label, n in sorted(patterns.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP]:
        add("procurements asking for", label, n)
    return rows


def allowed_numbers(sheet: list[dict]) -> set[float]:
    return numbers_in(json.dumps([[r["label"], r["value"]] for r in sheet]))


def checked(text: str, allowed: set[float]) -> list[float]:
    """Numbers the text states that the allowed set does not contain."""
    return sorted(n for n in numbers_in(text) if n not in allowed)


def summarise(conn: Conn, llm: LLM, sheet: list[dict], budget: Budget) -> tuple[str | None, str, float]:
    """(summary or None, status, cost). Regenerated once when a number is not in the fact sheet."""
    allowed, cost = allowed_numbers(sheet), 0.0
    user = "Fact sheet:\n" + untrusted("fact_sheet", json.dumps(sheet, ensure_ascii=False))
    for attempt in range(2):
        if budget.exhausted():
            break
        try:
            res = llm.json("market_summary", SUMMARY_SYSTEM, user, SUMMARY_SCHEMA)
        except LLMError:
            break
        budget.spend(res.usage.cost_usd, res.usage.input_tokens + res.usage.output_tokens)
        cost += res.usage.cost_usd
        log_call(conn, "market_summary", VERSION, res.usage, {"attempt": attempt})
        text = str(res.data.get("summary", "")).strip()
        if text and not checked(text, allowed):
            return text, "summary", cost
        user += "\n\nYour previous summary stated numbers that are not in the fact sheet. Use only the fact sheet's numbers."
    return None, "fact_sheet_only", cost


def build(conn: Conn, llm: LLM | None = None, *, lazy: bool = False, budget: Budget | None = None,
          seed: int = SEED, resolution: float = RESOLUTION) -> int:
    """Build the corpus graph, two Leiden levels and their fact sheets; summarise eagerly unless lazy. Caller commits."""
    budget = budget or Budget(cost_cap=float("inf"))
    nodes, edges = graph_rows(conn)
    keys = sorted(nodes)
    index = {k: i for i, k in enumerate(keys)}
    build_id = must(conn.execute("""INSERT INTO corpus_build (nodes, edges, seed, resolution, lazy) VALUES (%s, %s, %s, %s, %s) RETURNING id""",
                                 (len(nodes), len(edges), seed, resolution, lazy)).fetchone())["id"]
    db_id = {}
    for k in keys:
        db_id[k] = must(conn.execute("INSERT INTO corpus_node (build_id, type, key, label) VALUES (%s, %s, %s, %s) RETURNING id",
                                     (build_id, k[0], k[1], nodes[k])).fetchone())["id"]
    for t, a, b in sorted(edges):
        conn.execute("INSERT INTO corpus_edge (build_id, type, from_node, to_node) VALUES (%s, %s, %s, %s)", (build_id, t, db_id[a], db_id[b]))
    pairs = sorted({(index[a], index[b]) for _, a, b in edges})
    top = leiden(len(keys), pairs, seed, resolution) if keys else []
    total = 0.0
    for c in sorted(set(top)):
        members = [i for i, m in enumerate(top) if m == c]
        parent = _community(conn, build_id, 0, None, [keys[i] for i in members], db_id, llm, lazy, budget)
        total += parent[1]
        local = {g: j for j, g in enumerate(members)}
        sub = [(local[a], local[b]) for a, b in pairs if a in local and b in local]
        inner = leiden(len(members), sub, seed, resolution) if len(members) > 2 else [0] * len(members)
        if len(set(inner)) > 1:
            for s in sorted(set(inner)):
                total += _community(conn, build_id, 1, parent[0], [keys[members[j]] for j, m in enumerate(inner) if m == s], db_id, llm, lazy, budget)[1]
    conn.execute("UPDATE corpus_build SET summary_cost_usd = %s WHERE id = %s", (round(total, 6), build_id))
    return build_id


def _community(conn: Conn, build_id: int, level: int, parent: int | None, members: list[tuple[str, str]], db_id: dict,
               llm: LLM | None, lazy: bool, budget: Budget) -> tuple[int, float]:
    ocids = sorted(k for t, k in members if t == "Procurement")
    sheet = fact_sheet(conn, ocids)
    summary, status, cost = None, "pending" if lazy else "fact_sheet_only", 0.0
    if not lazy and llm is not None and ocids:
        summary, status, cost = summarise(conn, llm, sheet, budget)
    cid = must(conn.execute("""INSERT INTO corpus_community (build_id, level, parent_id, members, procurements, fact_sheet, summary,
            summary_status, summary_cost_usd) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                            (build_id, level, parent, sorted(db_id[m] for m in members), ocids, Jsonb(sheet), summary, status, round(cost, 6))).fetchone())["id"]
    return cid, cost


def latest_build(conn: Conn) -> int | None:
    row = conn.execute("SELECT id FROM corpus_build ORDER BY id DESC LIMIT 1").fetchone()
    return row["id"] if row else None


def ensure_summary(conn: Conn, community: dict, llm: LLM, budget: Budget) -> dict:
    """The lazy path: summarise a community the first time a query touches it, then keep the result."""
    if community["summary_status"] != "pending":
        return community
    summary, status, cost = summarise(conn, llm, community["fact_sheet"], budget)
    conn.execute("""UPDATE corpus_community SET summary = %s, summary_status = %s, summary_cost_usd = summary_cost_usd + %s WHERE id = %s""",
                 (summary, status, round(cost, 6), community["id"]))
    return {**community, "summary": summary, "summary_status": status}
