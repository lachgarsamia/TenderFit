"""Award and contract notices (UK6, UK7) normalised into award_record (spec 4.1).

The importer already fetches every release and keeps award notices raw (raw_release + linked_notice). This module reads
them locally: no network. Buyer, CPV codes and regions fall back to the procurement's own tender notice when the award
release does not repeat them. The number of bids is kept only when the release states it."""
import json
from datetime import datetime, timedelta, timezone

from tenderfit.db import Conn
from tenderfit.ingest.normalise import _cpv, _regions, parse_ts


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _bids(release: dict) -> int | None:
    for s in (release.get("bids") or {}).get("statistics", []):
        if s.get("measure") in ("bids", "validBids") and isinstance(s.get("value"), int):
            return s["value"]
    n = (release.get("tender") or {}).get("numberOfTenderers")
    return n if isinstance(n, int) else None


def normalise_award(release: dict, notice_type: str, tender_fields: dict | None) -> list[dict]:
    """One row per (award, supplier). Empty for a release with no awards."""
    tender = release.get("tender") or {}
    fields = tender_fields or {}
    buyer = release.get("buyer") or {}
    parties = {p.get("id"): p for p in release.get("parties", [])}
    rows = []
    for award in release.get("awards", []):
        when = parse_ts(award.get("date")) or parse_ts(release.get("date"))
        value = award.get("value") or {}
        suppliers = award.get("suppliers") or [{}]
        for s in suppliers:
            scale = ((parties.get(s.get("id")) or {}).get("details") or {}).get("scale")
            rows.append({
                "award_id": str(award.get("id", "1")),
                "buyer_id": buyer.get("id") or fields.get("buyer_id"),
                "buyer_name": buyer.get("name") or fields.get("buyer_name"),
                "cpv": _cpv(tender) or list(fields.get("cpv") or []),
                "regions": _regions(tender) or list(fields.get("regions") or []),
                "estimated_value": _num((tender.get("value") or {}).get("amount")) or _num((fields.get("value") or {}).get("amount")),
                "awarded_value": _num(value.get("amount")),
                "currency": value.get("currency") or (tender.get("value") or {}).get("currency"),
                "award_date": when.date() if when else None,
                "supplier_id": s.get("id"),
                "supplier_name": s.get("name"),
                "supplier_sme": {"sme": True, "large": False}.get(str(scale).lower()) if scale else None,
                "bids": _bids(release),
                "procedure": tender.get("procurementMethodDetails") or tender.get("procurementMethod") or fields.get("procurement_method"),
            })
    return rows


def refresh(conn: Conn) -> dict:
    """Normalise every stored award notice not yet in award_record. Idempotent. Caller commits."""
    todo = conn.execute("""SELECT l.ocid, l.release_id, l.notice_type, l.published_at, r.id AS raw_id, r.payload,
            (SELECT v.fields FROM notice_version v WHERE v.ocid = l.ocid ORDER BY v.published_at DESC, v.release_id DESC LIMIT 1) AS fields
        FROM linked_notice l JOIN raw_release r ON r.id = l.raw_release_id
        WHERE l.kind = 'award' AND NOT EXISTS (SELECT 1 FROM award_record a WHERE a.ocid = l.ocid AND a.release_id = l.release_id)
        ORDER BY l.published_at, l.release_id""").fetchall()
    added = 0
    for t in todo:
        for row in normalise_award(json.loads(t["payload"]), t["notice_type"], t["fields"]):
            added += conn.execute("""INSERT INTO award_record (ocid, release_id, award_id, raw_release_id, notice_type, buyer_id, buyer_name,
                    cpv, regions, estimated_value, awarded_value, currency, award_date, supplier_id, supplier_name, supplier_sme, bids,
                    procedure, published_at)
                VALUES (%(ocid)s, %(rid)s, %(award_id)s, %(raw)s, %(nt)s, %(buyer_id)s, %(buyer_name)s, %(cpv)s, %(regions)s,
                    %(estimated_value)s, %(awarded_value)s, %(currency)s, %(award_date)s, %(supplier_id)s, %(supplier_name)s,
                    %(supplier_sme)s, %(bids)s, %(procedure)s, %(published)s)
                ON CONFLICT DO NOTHING""", {**row, "ocid": t["ocid"], "rid": t["release_id"], "raw": t["raw_id"], "nt": t["notice_type"],
                                           "published": t["published_at"]}).rowcount
    return {"notices": len(todo), "awards": added}


def backfill(conn: Conn, client, months: int, now: datetime | None = None) -> dict:
    """Fetch `months` of releases (tenders and awards) from Find a Tender, then normalise the awards. A 12-month backfill
    is hours of paging; it runs only from the command line with --confirm."""
    from tenderfit.ingest.importer import run_import
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=round(months * 30.44))
    stats = run_import(conn, client, since, now, advance_watermark=False, now=now)
    out = refresh(conn)
    conn.commit()
    return {"window": [since.isoformat(), now.isoformat()], "import": stats, **out}

