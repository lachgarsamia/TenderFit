"""Pick the real packs for tenderbench-synth (REAL tenders, SYNTHETIC suppliers) and write the dataset skeleton.

    python scripts/select_packs.py [--extra 012345-2024,...] [--max 24] [--offline]

Candidates are the 24 procurements of eval/real/fts-2023 (each has a real F14 correction) plus any --extra notice ids.
Each notice's OCDS release comes from the public Find a Tender API (free, Open Government Licence), one request at a time.
Documents behind buyer portals are NOT fetched: the script lists them in SELECTION.md for a person to download by hand,
and never tries to get around a portal's 403 or login.

Selection, in order: a mix of works, goods and services (round-robin by category); at least 4 with a real amendment;
10-25 requirements preferred, but the count is only known after extraction, so the number of lots and stated selection
criteria are recorded as a proxy and the requirement count is checked again after `eval extract`.
"""
import argparse
import json
import re
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tenderfit.ingest.client import retry_after_seconds  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "eval/real/fts-2023/sources.json"
OUT = ROOT / "eval/datasets/tenderbench-synth"
API = "https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages/"
DEV_PACKS = 4


def _ref_to_id(ref: str) -> str | None:
    m = re.search(r"(\d{4})/S\s*\d+-(\d{6})", ref or "")
    return f"{m.group(2)}-{m.group(1)}" if m else None


def fetch(notice_id: str, http: httpx.Client, cache: Path, offline: bool) -> dict | None:
    path = cache / f"{notice_id}.json"
    if path.exists():
        return json.loads(path.read_text())
    if offline:
        return None
    for attempt in range(6):
        r = http.get(API + notice_id)
        time.sleep(2.0)  # a public service: one request every two seconds
        if r.status_code != 429:
            break
        wait = retry_after_seconds(r.headers.get("retry-after"), default=30 * (attempt + 1))
        print(f"  {notice_id}: rate limited, waiting {wait:.0f}s", file=sys.stderr)
        time.sleep(wait)
    if r.status_code != 200:
        print(f"  {notice_id}: HTTP {r.status_code}, skipped", file=sys.stderr)
        return None
    release = r.json()["releases"][0]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(release, indent=1) + "\n")
    return release


def describe(release: dict) -> dict:
    t = release.get("tender", {})
    lots = [str(lot["id"]) for lot in t.get("lots", [])] or ["1"]
    regions: dict[str, list[str]] = {}
    for item in t.get("items", []):
        lot = str(item.get("relatedLot") or "1")
        for a in item.get("deliveryAddresses", []):
            if a.get("region"):
                regions.setdefault(lot, []).append(a["region"])
    criteria = sum(len((lot.get("selectionCriteria") or {}).get("criteria", [])) for lot in t.get("lots", []))
    docs = [{"id": d.get("id"), "type": d.get("documentType"), "url": d.get("url"), "title": d.get("title")}
            for d in t.get("documents", [])]
    return {"category": t.get("mainProcurementCategory") or "unknown", "lots": lots,
            "lot_regions": {k: sorted(set(v)) for k, v in regions.items()},
            "deadline": (t.get("tenderPeriod") or {}).get("endDate"), "criteria": criteria,
            "portal": t.get("submissionMethodDetails") or "", "documents": docs, "title": t.get("title", "")}


def select(cands: list[dict], k: int) -> list[dict]:
    """Round-robin over categories, each queue ordered by amendment first, then by notice id, so the choice is fixed."""
    queues: dict[str, list[dict]] = {}
    for c in sorted(cands, key=lambda c: (not c["amendments"], c["id"])):
        queues.setdefault(c["category"], []).append(c)
    out: list[dict] = []
    while len(out) < k and any(queues.values()):
        for cat in sorted(queues):
            if queues[cat] and len(out) < k:
                out.append(queues[cat].pop(0))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--extra", default="", help="comma-separated Find a Tender notice ids to add as candidates")
    ap.add_argument("--max", type=int, default=24)
    ap.add_argument("--min", type=int, default=16)
    ap.add_argument("--offline", action="store_true", help="use only releases already cached in the dataset")
    a = ap.parse_args()
    sources = json.loads(SOURCES.read_text())
    originals = {nid: s for nid, s in sources.items() if not s["form"].startswith("F14")}
    corrections: dict[str, list[tuple[str, dict]]] = {}
    for nid, s in sources.items():
        if s["form"].startswith("F14") and (orig := _ref_to_id(s["original_reference"])):
            corrections.setdefault(orig, []).append((nid, s))
    extra = [x.strip() for x in a.extra.split(",") if x.strip()]
    cache = OUT / "releases"
    cands = []
    with httpx.Client(timeout=30, headers={"User-Agent": "tenderfit-eval"}) as http:
        for nid in sorted(originals) + extra:
            release = fetch(nid, http, cache, a.offline)
            if not release:
                continue
            d = describe(release)
            if not d["deadline"]:
                print(f"  {nid}: no tender deadline in the release, skipped", file=sys.stderr)
                continue
            src = originals.get(nid, {})
            if src.get("submission"):  # the original notice's own deadline: a later release can carry the amended one
                d["release_deadline"], d["deadline"] = d["deadline"], src["submission"]
            dispatch = src.get("dispatch") or release["date"][:10]
            ams = []
            for cid, cs in sorted(corrections.get(nid, [])):
                rel = fetch(cid, http, cache, a.offline)
                if not rel:
                    continue
                if rel["ocid"] != release["ocid"]:
                    print(f"  {cid}: OCID differs from {nid}, not used as its amendment", file=sys.stderr)
                    continue
                new = next((c["new"].split()[0] for c in cs["changes"] if "time limit" in c["label"].lower()), None)
                inverted = (rel["date"], rel["id"]) <= (release["date"], release["id"])
                ams.append({"notice": cid, "release": f"releases/{cid}.json",
                            "unusable": "the API dates the original release after this correction, so the correction "
                                        "would not become the current version" if inverted else None, "changes": [
                    {k: " ".join(str(v).split()) for k, v in c.items()} for c in cs["changes"]], "new_deadline": new})
            cands.append({"id": nid, "ocid": release["ocid"], "dispatch": dispatch, "amendments": ams, "url": src.get("url"), **d})
    chosen = select(cands, a.max)
    if len(chosen) < a.min:
        raise SystemExit(f"only {len(chosen)} usable packs; at least {a.min} are needed (add --extra notice ids)")
    with_amend = sum(bool(c["amendments"]) for c in chosen)
    if with_amend < 4:
        raise SystemExit(f"only {with_amend} chosen packs have a real amendment; at least 4 are needed")
    dev = [c["ocid"] for c in select(chosen, DEV_PACKS)]
    write(chosen, dev, cands)
    print(json.dumps({"candidates": len(cands), "chosen": len(chosen), "with_amendment": with_amend,
                      "categories": {k: sum(c["category"] == k for c in chosen) for k in sorted({c["category"] for c in chosen})},
                      "development": dev}, indent=2))


def write(chosen: list[dict], dev: list[str], cands: list[dict]) -> None:
    (OUT / "packs").mkdir(parents=True, exist_ok=True)
    for c in chosen:
        d = OUT / "packs" / c["id"]
        d.mkdir(exist_ok=True)
        deadline = c["deadline"][:10]
        # Assessed on the dispatch date, or at the latest two days before the deadline: the supplier reads a live notice.
        today = min(date.fromisoformat(c["dispatch"]), date.fromisoformat(deadline) - timedelta(days=2)).isoformat()
        pack = {"id": c["id"], "ocid": c["ocid"], "title": c["title"], "category": c["category"], "today": today,
                "deadline": c["deadline"], "releases": [f"releases/{c['id']}.json"], "amendments": c["amendments"],
                "lot_regions": c["lot_regions"], "documents": {}, "essential_documents": [],
                "hand_download": [x for x in c["documents"]], "portal": c["portal"], "notice_url": c["url"]}
        (d / "pack.json").write_text(json.dumps(pack, indent=1) + "\n")
    test = [c["ocid"] for c in chosen if c["ocid"] not in dev]
    (OUT / "splits.json").write_text(json.dumps({"version": 1, "state": "draft", "partitions": {
        "development": dev, "calibration": [], "test": test}, "files": {}}, indent=2) + "\n")
    meta = {"version": "synth-1", "kind": "real-tenders-synthetic-suppliers",
            "today": min(json.loads((OUT / "packs" / c["id"] / "pack.json").read_text())["today"] for c in chosen),
            "note": "REAL tenders from Find a Tender; SYNTHETIC supplier profiles. Per-pack dates are in packs/*/pack.json."}
    (OUT / "dataset.json").write_text(json.dumps(meta, indent=1) + "\n")
    lines = ["# Pack selection: tenderbench-synth", "",
             "**REAL tenders, SYNTHETIC suppliers.** The notices below are real Find a Tender notices (Open Government Licence). "
             "No supplier in this dataset is real.", "",
             f"Written by `scripts/select_packs.py`. {len(chosen)} of {len(cands)} candidate procurements chosen; "
             f"{sum(bool(c['amendments']) for c in chosen)} carry a real F14 correction. Requirement counts are unknown "
             "until `eval extract` has run; the 10-25 preference is checked then.", "",
             "| Notice | OCID | Category | Lots | Deadline | Amendments | Split |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for c in chosen:
        lines.append(f"| [{c['id']}]({c['url']}) | `{c['ocid']}` | {c['category']} | {len(c['lots'])} | {c['deadline'][:10]} | "
                     f"{', '.join(x['notice'] for x in c['amendments']) or 'none'} | {'development' if c['ocid'] in dev else 'test'} |")
    lines += ["", "## Documents to download by hand", "",
              "The release lists these documents, but they sit on buyer portals that need a login or refuse automated "
              "requests (HTTP 403). Download each one in a browser, save it under `packs/<notice>/docs/`, and add "
              "`\"<url>\": \"packs/<notice>/docs/<file>\"` to that pack's `documents` map. Do not script around the portal.", ""]
    for c in chosen:
        lines.append(f"- **{c['id']}** ({c['title'][:80]}): portal {c['portal'] or 'not stated'}; notice {c['url']}")
        for x in c["documents"]:
            lines.append(f"  - {x['type']} `{x['id']}`: {x['url'] or 'no URL in the release (portal only)'}")
    (OUT / "SELECTION.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
