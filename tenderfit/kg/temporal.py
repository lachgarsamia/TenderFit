"""Version intervals are ordered by publication time/release ID, never by database insertion ID.

Closing an interval creates a transaction-time revision; historical system-time reads remain reproducible.
"""
import hashlib
import json
from datetime import datetime, timezone

from psycopg.types.json import Jsonb

from tenderfit.db import must
from tenderfit.documents.text import normalise
from tenderfit.kg.ontology import Edge, Node
from tenderfit.kg.verify import ENTAILMENT_THRESHOLD, edge_statement, verify, verify_deterministic

PROMPT_VERSION = "kg-v1"


def document_labels(conn, version: int) -> dict[int, str]:
    """Each document's label for slots and Passage nodes. Two documents of one owner that share a label ("Appendix C"
    twice) are told apart by a stable suffix, ordered by file name then source, so slots never collide."""
    rows = conn.execute("""SELECT d.id, d.owner_profile_id AS owner, coalesce(d.filename, '') AS filename, coalesce(d.url, '') AS url,
            coalesce((SELECT min(r.label) FROM document_ref r WHERE r.document_id = d.id), d.filename, 'document') AS label
        FROM document d WHERE d.version_id = %s ORDER BY d.id""", (version,)).fetchall()
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        groups.setdefault((r["owner"], normalise(r["label"])), []).append(r)
    out = {}
    for group in groups.values():
        group.sort(key=lambda r: (r["filename"], r["url"], r["id"]))
        for i, r in enumerate(group, 1):
            out[r["id"]] = r["label"] if len(group) == 1 else f"{r['label']} #{i}"
    return out


def ambiguous_labels(conn, version: int, profile: int | None) -> frozenset[str]:
    """Normalised document labels that name more than one document this supplier can see. A Document node with one of
    these labels cannot be tied to a single document, so its edges are not verified."""
    rows = conn.execute("""SELECT coalesce((SELECT min(r.label) FROM document_ref r WHERE r.document_id = d.id), d.filename, 'document') AS label
        FROM document d WHERE d.version_id = %s AND (d.owner_profile_id IS NULL OR d.owner_profile_id = %s)""", (version, profile)).fetchall()
    seen: dict[str, int] = {}
    for r in rows:
        seen[normalise(r["label"])] = seen.get(normalise(r["label"]), 0) + 1
    return frozenset(k for k, n in seen.items() if n > 1)


def _check(e: Edge, by_id: dict[str, Node], text: str, tier: str, ambiguous: frozenset[str], nli) -> tuple[str | None, float | None]:
    if tier != "llm":
        return verify_deterministic(e, by_id, text), None
    failed = verify(e, by_id, text)
    if failed is None and any(by_id[x].type == "Document" and normalise(by_id[x].label) in ambiguous for x in (e.source, e.target)):
        failed = "ambiguous_document"
    score = None
    if nli is not None:
        score = round(nli.predict([(e.quote, edge_statement(e, by_id))])[0][0], 4)
        if failed is None and score < ENTAILMENT_THRESHOLD:
            failed = "entailment"
    return failed, score


def publish(conn, version: int, passage: int, slot: str, nodes: list[Node], edges: list[Edge],
            profile: int | None, *, tier: str = "llm", ambiguous: frozenset[str] = frozenset(), nli=None) -> list[int]:
    """Publish a completely extracted passage. Caller owns the transaction; partial extraction must not call this.
    nli, when given (setting kg_entailment), also requires the quote to entail the edge; its score is stored either way."""
    if tier not in ("llm", "deterministic"):
        raise ValueError("invalid tier")
    if len({n.id for n in nodes}) != len(nodes):
        raise ValueError("duplicate node IDs")
    p = conn.execute("""SELECT p.text, d.owner_profile_id, nv.ocid, nv.published_at, nv.release_id
        FROM passage p JOIN document d ON d.id=p.document_id JOIN notice_version nv ON nv.id=d.version_id
        WHERE p.id=%s AND d.version_id=%s AND d.owner_profile_id IS NOT DISTINCT FROM %s""", (passage, version, profile)).fetchone()
    if not p:
        raise ValueError("passage not found in this version/ownership scope")
    digest = hashlib.sha256(p["text"].encode()).hexdigest()
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"kg:{p['ocid']}:{profile}",))
    built = conn.execute("SELECT content_sha256 FROM kg_build WHERE version_id=%s AND slot=%s AND owner_profile_id IS NOT DISTINCT FROM %s",
                         (version, slot, profile)).fetchone()
    if built:
        if built["content_sha256"] != digest:
            raise ValueError("published passage changed in place; create a new notice version")
        return [r["edge_id"] for r in conn.execute("SELECT edge_id FROM kg_evidence WHERE version_id=%s AND passage_id=%s ORDER BY edge_id", (version, passage))]
    later = conn.execute("""SELECT 1 FROM kg_build b JOIN notice_version nv ON nv.id=b.version_id
        WHERE nv.ocid=%s AND b.slot=%s AND b.owner_profile_id IS NOT DISTINCT FROM %s
          AND (nv.published_at,nv.release_id) > (%s,%s) LIMIT 1""", (p["ocid"], slot, profile, p["published_at"], p["release_id"])).fetchone()
    if later:
        raise ValueError("out-of-order KG publication requires a chronological rebuild")
    by_id = {n.id: n for n in nodes}
    if any(e.source not in by_id or e.target not in by_id for e in edges):
        raise ValueError("edge names a missing endpoint")
    stored = {}
    for n in nodes:
        row = conn.execute("""INSERT INTO kg_node (ocid,type,key,attrs,owner_profile_id) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (ocid,type,key,owner_profile_id) DO NOTHING RETURNING id""",
                           (p["ocid"], n.type, n.identity(), Jsonb(n.model_dump(mode="json", exclude={"id"})), profile)).fetchone()
        if not row:
            row = must(conn.execute("SELECT id FROM kg_node WHERE ocid=%s AND type=%s AND key=%s AND owner_profile_id IS NOT DISTINCT FROM %s",
                                    (p["ocid"], n.type, n.identity(), profile)).fetchone())
        stored[n.id] = row["id"]
    old = conn.execute("""SELECT * FROM kg_edge WHERE ocid=%s AND slot=%s AND owner_profile_id IS NOT DISTINCT FROM %s
        AND invalidated_at IS NULL AND valid_to_version IS NULL ORDER BY id""", (p["ocid"], slot, profile)).fetchall()
    proposed = {}
    for e in edges:
        failed, score = _check(e, by_id, p["text"], tier, ambiguous, nli)
        signature = hashlib.sha256(json.dumps([stored[e.source], stored[e.target], e.type, e.quote, tier, failed]).encode()).hexdigest()
        proposed[signature] = (e, failed, score)
    stamp = datetime.now(timezone.utc)
    previous = conn.execute("""SELECT id FROM notice_version WHERE ocid=%s AND (published_at,release_id)<(%s,%s)
        ORDER BY published_at DESC,release_id DESC LIMIT 1""", (p["ocid"], p["published_at"], p["release_id"])).fetchone()
    removed = [e for e in old if e["signature"] not in proposed]
    for e in removed:
        if not previous:
            raise ValueError("cannot close an interval without a previous version")
        conn.execute("UPDATE kg_edge SET invalidated_at=%s WHERE id=%s", (stamp, e["id"]))
        closed = must(conn.execute("""INSERT INTO kg_edge (ocid,type,from_node,to_node,passage_id,quote,tier,status,failed_check,slot,signature,
            valid_from_version,valid_to_version,recorded_at,supersedes,owner_profile_id,prompt_version)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                     (e["ocid"], e["type"], e["from_node"], e["to_node"], e["passage_id"], e["quote"], e["tier"], e["status"],
                      e["failed_check"], slot, e["signature"], e["valid_from_version"], previous["id"], stamp,
                      e["supersedes"], profile, e["prompt_version"])).fetchone())["id"]
        conn.execute("""INSERT INTO kg_evidence (edge_id,version_id,passage_id)
            SELECT %s,version_id,passage_id FROM kg_evidence WHERE edge_id=%s""", (closed, e["id"]))
        if e["supersedes"]:
            _supersedes(conn, closed, e["supersedes"], e["ocid"], e["valid_from_version"], profile)
    kept = {e["signature"]: e["id"] for e in old if e["signature"] in proposed}
    result = []
    for signature, (e, failed, score) in proposed.items():
        eid = kept.get(signature)
        if eid is None:
            predecessors = [o for o in removed if o["type"] == e.type and o["from_node"] == stored[e.source]]
            replacements = [pe for pe, _, _ in proposed.values() if pe.type == e.type and stored[pe.source] == stored[e.source]]
            supersedes = predecessors[0]["id"] if len(predecessors) == len(replacements) == 1 else None
            eid = must(conn.execute("""INSERT INTO kg_edge (ocid,type,from_node,to_node,passage_id,quote,tier,status,failed_check,
                slot,signature,valid_from_version,recorded_at,supersedes,owner_profile_id,prompt_version,entailment)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                                   (p["ocid"], e.type, stored[e.source], stored[e.target], passage, e.quote, tier,
                                    "unverified" if failed else "verified", failed, slot, signature, version, stamp,
                                    supersedes, profile, PROMPT_VERSION, score)).fetchone())["id"]
            if supersedes:
                _supersedes(conn, eid, supersedes, p["ocid"], version, profile)
        conn.execute("INSERT INTO kg_evidence (edge_id,version_id,passage_id) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING", (eid, version, passage))
        result.append(eid)
    conn.execute("INSERT INTO kg_build (version_id,slot,content_sha256,owner_profile_id,prompt_version) VALUES (%s,%s,%s,%s,%s)",
                 (version, slot, digest, profile, PROMPT_VERSION))
    return result


def _supersedes(conn, new: int, old: int, ocid: str, version: int, profile: int | None) -> None:
    conn.execute("""INSERT INTO kg_supersession (new_edge, old_edge, ocid, version_id, owner_profile_id) VALUES (%s,%s,%s,%s,%s)
                    ON CONFLICT DO NOTHING""", (new, old, ocid, version, profile))


def supersession_chain(conn, edge: int, profile: int | None) -> list[int]:
    """The edge and every edge it replaced, newest first, read from the SUPERSEDES relation."""
    chain, seen = [edge], {edge}
    while True:
        row = conn.execute("""SELECT s.old_edge FROM kg_supersession s WHERE s.new_edge = %s
            AND (s.owner_profile_id IS NULL OR s.owner_profile_id = %s) ORDER BY s.old_edge LIMIT 1""", (chain[-1], profile)).fetchone()
        if not row or row["old_edge"] in seen:
            return chain
        chain.append(row["old_edge"])
        seen.add(row["old_edge"])


def as_of(conn, version: int, profile: int | None, *, known_at: datetime | None = None, include_unverified: bool = False) -> list[dict]:
    """Inclusive valid-time intervals, half-open transaction-time intervals; supplier scope on both nodes and edge."""
    return conn.execute("""SELECT e.*, a.type AS source_type,a.attrs AS source,b.type AS target_type,b.attrs AS target,
            f.release_id AS from_release,t.release_id AS to_release
        FROM kg_edge e JOIN kg_node a ON a.id=e.from_node JOIN kg_node b ON b.id=e.to_node
        JOIN notice_version v ON v.id=%(v)s AND v.ocid=e.ocid
        JOIN notice_version f ON f.id=e.valid_from_version LEFT JOIN notice_version t ON t.id=e.valid_to_version
        WHERE (e.owner_profile_id IS NULL OR e.owner_profile_id=%(p)s)
          AND (a.owner_profile_id IS NULL OR a.owner_profile_id=%(p)s) AND (b.owner_profile_id IS NULL OR b.owner_profile_id=%(p)s)
          AND (f.published_at,f.release_id)<=(v.published_at,v.release_id)
          AND (t.id IS NULL OR (v.published_at,v.release_id)<=(t.published_at,t.release_id))
          AND e.recorded_at<=%(at)s AND (e.invalidated_at IS NULL OR e.invalidated_at>%(at)s)
          AND (%(all)s OR e.status='verified') ORDER BY e.id""",
                        {"v": version, "p": profile, "at": known_at or datetime.now(timezone.utc), "all": include_unverified}).fetchall()


def location_label(doc: str, section: str | None, ordinal: int) -> str:
    """A passage's place in its notice, stable across versions: the label of a deterministic-tier Passage node."""
    return f"{doc} · {section or 'untitled'} · ¶{ordinal}"


def passage_location(conn, passage: int) -> str | None:
    row = conn.execute("SELECT d.id AS doc, d.version_id, p.section, p.ordinal FROM passage p "
                       "JOIN document d ON d.id = p.document_id WHERE p.id = %s", (passage,)).fetchone()
    return location_label(document_labels(conn, row["version_id"])[row["doc"]], row["section"], row["ordinal"]) if row else None


def graph_links(conn, version: int, passage: int, profile: int | None, max_hops: int = 2) -> list[dict]:
    edges = as_of(conn, version, profile)
    evidence = conn.execute("""SELECT ev.edge_id,ev.passage_id FROM kg_evidence ev JOIN passage p ON p.id=ev.passage_id
        JOIN document d ON d.id=p.document_id WHERE ev.version_id=%s AND d.version_id=%s
        AND (d.owner_profile_id IS NULL OR d.owner_profile_id=%s) ORDER BY ev.edge_id,ev.passage_id""", (version, version, profile)).fetchall()
    passages: dict[int, list[int]] = {}
    for ev in evidence:
        passages.setdefault(ev["edge_id"], []).append(ev["passage_id"])
    edges = [e for e in edges if e["id"] in passages]
    # A deterministic edge is evidenced by both of its passages; it is followed only from its source, never backwards.
    # Its source node is labelled with the source passage's location, which an extended edge keeps across versions.
    here = passage_location(conn, passage) if any(e["tier"] != "llm" for e in edges) else None
    frontier = {e["from_node"] for e in edges if passage in passages[e["id"]] and (e["tier"] == "llm" or e["source"].get("label") == here)}
    seen, hits = set(frontier), {}
    for _ in range(min(max_hops, 2)):
        following = set()
        for e in edges:
            # A USES_TERM path reaches its defining passage against the DEFINES direction.
            reverse_definition = e["type"] == "DEFINES" and e["to_node"] in frontier
            if e["from_node"] in frontier or reverse_definition:
                assert e["status"] == "verified"
                following.add(e["from_node"] if reverse_definition else e["to_node"])
                for pid in passages[e["id"]]:
                    if pid != passage:
                        hits[pid] = {"id": pid, "kind": "KG", "label": f"{e['type']}: {e['target']['label']}"}
        frontier = following - seen
        seen |= following
    return [hits[k] for k in sorted(hits)][:20]


def reusable(conn, verdict: int, old_version: int, new_version: int, passage: int, profile: int | None) -> bool:
    """A carried verdict stays valid only if every verified edge it could have read is still current at the new version, and
    no new verified edge now starts at the requirement's own passage. A closed or superseded edge on its path reopens it."""
    if old_version == new_version:
        return True
    read = {r["passage_id"] for r in conn.execute("SELECT passage_id FROM verdict_citation WHERE verdict_id=%s", (verdict,))}
    row = conn.execute("SELECT retrieval FROM verdict WHERE id=%s", (verdict,)).fetchone()
    read |= {e["passage_id"] for e in (row["retrieval"] if row and row["retrieval"] else []) if e.get("passage_id")}
    before = {e["id"] for e in as_of(conn, old_version, profile)}
    used = {r["edge_id"] for r in conn.execute(
        "SELECT edge_id FROM kg_evidence WHERE version_id=%s AND passage_id = ANY(%s)", (old_version, sorted(read)))} & before
    now = {e["id"] for e in as_of(conn, new_version, profile)}
    if used - now:
        return False
    touching = {r["edge_id"] for r in conn.execute(
        "SELECT edge_id FROM kg_evidence WHERE version_id=%s AND passage_id=%s", (new_version, passage))} & now
    return touching <= before
