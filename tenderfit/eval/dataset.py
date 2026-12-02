"""Procurement-level partitions and content integrity, checked before any database/model work."""
import hashlib
import json
from pathlib import Path

PARTITIONS = ("development", "calibration", "test")


def local_file(root: Path, name: str) -> Path:
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError(f"dataset file missing or outside dataset: {name}")
    return path


def inventory(root: Path, gold: dict) -> tuple[dict[str, str], dict[str, str]]:
    """Return notice→OCID and path→SHA256. All versions of a pack must have the same OCID."""
    files = {"gold.json"} | {f"profiles/{f.name}" for f in sorted((root / "profiles").glob("*.json"))}  # synthetic suppliers
    ocids = {}
    for notice in gold["notices"]:
        if notice["id"] in ocids:
            raise ValueError("duplicate notice id")
        releases = notice["releases"] + [a["release"] for a in notice.get("amendments", [])]
        sources = {json.loads(local_file(root, name).read_text())["ocid"] for name in releases}
        if len(sources) != 1:
            raise ValueError("a pack's releases must belong to exactly one procurement")
        ocids[notice["id"]] = sources.pop()
        files.update(releases)
        for version in [notice, *notice.get("amendments", [])]:
            files.update(version.get("documents", {}).values())
            files.update(u["file"] for u in version.get("uploads", []))
        ids = set()
        for req in notice["requirements"]:
            if req["id"] in ids:
                raise ValueError("duplicate requirement id within pack")
            ids.add(req["id"])
            if "hops" in req and (type(req["hops"]) is not int or req["hops"] not in (0, 1, 2)):
                raise ValueError("hops must be 0, 1 or 2")
            for evidence in req.get("evidence_passages", []):
                if not evidence.get("document") or not evidence.get("quote_contains") or type(evidence.get("page")) is not int or evidence["page"] < 1:
                    raise ValueError("evidence gold needs document, positive page and quote_contains")
    return ocids, {name: hashlib.sha256(local_file(root, name).read_bytes()).hexdigest() for name in sorted(files)}


def validate_partitions(manifest: dict, ocids: dict[str, str]) -> None:
    partitions = manifest.get("partitions", {})
    if set(partitions) != set(PARTITIONS):
        raise ValueError("manifest needs development, calibration and test partitions")
    assigned: set[str] = set()
    for values in partitions.values():
        if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
            raise ValueError("partitions must be lists of procurement OCIDs")
        if len(set(values)) != len(values) or assigned.intersection(values):
            raise ValueError("duplicate procurement or cross-split leakage")
        assigned.update(values)
    if assigned != set(ocids.values()):
        raise ValueError("every procurement must occur in exactly one partition; no unknown OCIDs")


def freeze(root: Path) -> dict:
    manifest_path = root / "splits.json"
    manifest = json.loads(manifest_path.read_text())
    if manifest.get("state") == "frozen":
        raise ValueError("split manifest is already frozen; create a new dataset version")
    gold = json.loads((root / "gold.json").read_text())
    if not gold.get("notices"):
        raise ValueError("cannot freeze an empty dataset")
    ocids, hashes = inventory(root, gold)
    validate_partitions(manifest, ocids)
    if not manifest["partitions"]["development"]:
        raise ValueError("freeze needs a development partition (8 packs planned): tuning may use only that split")
    manifest.update(state="frozen", files=hashes)
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


def load(root: Path, split: str | None = None) -> tuple[dict, dict]:
    gold = json.loads((root / "gold.json").read_text())
    if not gold.get("notices"):
        raise ValueError("dataset has no labelled packs; complete annotation before evaluation")
    ocids, hashes = inventory(root, gold)
    meta = {"dataset_sha256": hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest(),
            "split": split, "split_sha256": None, "procurements": ocids}
    manifest_path = root / "splits.json"
    if manifest_path.exists():
        if split is None:
            raise ValueError("partitioned datasets require an explicit --split")
        raw = manifest_path.read_bytes()
        manifest = json.loads(raw)
        if manifest.get("state") != "frozen":
            raise ValueError("split manifest is not frozen")
        validate_partitions(manifest, ocids)
        if hashes != manifest.get("files"):
            raise ValueError("dataset content changed since the split was frozen")
        if split not in PARTITIONS:
            raise ValueError("unknown split")
        selected = set(manifest["partitions"][split])
        gold = {**gold, "notices": [n for n in gold["notices"] if ocids[n["id"]] in selected]}
        if not gold["notices"]:
            raise ValueError("selected split is empty")
        meta["split_sha256"] = hashlib.sha256(raw).hexdigest()
    elif split:
        raise ValueError("--split requires splits.json")
    return gold, meta
