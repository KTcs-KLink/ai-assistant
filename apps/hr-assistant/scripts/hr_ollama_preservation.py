"""Hash protected HR inputs without importing application/provider code or secrets.

Run snapshot once BEFORE the local experiment, then verify against that immutable
manifest. All reports are written outside the protected Nov-10 output tree.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
PRIOR = WORKSPACE / "outputs/klink_hr_unified_20261110"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_new(path: Path, value: dict) -> None:
    path = path.resolve()
    if path.is_relative_to(PRIOR.resolve()):
        raise ValueError("Reports must remain outside the protected prior-output tree")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def capture(prior: Path = PRIOR) -> dict:
    prior = prior.resolve()
    baseline_path = prior / "data-v3/baseline-inventory.json"
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    paths: dict[Path, set[str]] = {}
    expected: dict[Path, str] = {}
    for row in baseline["files"]:
        path = Path(row["path"]).resolve()
        paths.setdefault(path, set()).add("original_646_inventory")
        expected[path] = row["sha256"]
    prior_files = sorted(path.resolve() for path in prior.rglob("*") if path.is_file())
    for path in prior_files:
        if path.name == ".env" or path.name.startswith(".env."):
            raise ValueError("Environment files must never enter the preservation manifest")
        paths.setdefault(path, set()).add("nov10_versioned_outputs")
    files = []
    mismatches = []
    for path, roles in sorted(paths.items(), key=lambda item: str(item[0])):
        actual = sha256(path) if path.is_file() else None
        recorded = expected.get(path)
        if recorded is not None and actual != recorded:
            mismatches.append(str(path))
        files.append(dict(path=str(path), roles=sorted(roles), sha256=actual,
                          bytes=path.stat().st_size if path.is_file() else None,
                          prior_expected_sha256=recorded))
    return dict(schema="klink.hr.ollama.preservation.v1",
                recorded_at=datetime.now(timezone.utc).isoformat(),
                baseline_inventory=str(baseline_path), baseline_inventory_sha256=sha256(baseline_path),
                baseline_rows=len(baseline["files"]), prior_tree=str(prior),
                prior_tree_files=len(prior_files), unique_files=len(files), files=files,
                initial_baseline_mismatches=mismatches, passed=not mismatches,
                originals_modified=False, credential_values_read=False,
                external_database_writes=0, supabase_ingestion="HOLD")


def verify(manifest: dict) -> dict:
    changed = []
    missing = []
    for row in manifest["files"]:
        path = Path(row["path"])
        if not path.is_file():
            missing.append(str(path))
        elif sha256(path) != row["sha256"]:
            changed.append(str(path))
    prior = Path(manifest["prior_tree"]).resolve()
    expected = {Path(row["path"]).resolve() for row in manifest["files"]
                if "nov10_versioned_outputs" in row["roles"]}
    added = sorted(str(path.resolve()) for path in prior.rglob("*")
                   if path.is_file() and path.resolve() not in expected)
    return dict(schema="klink.hr.ollama.preservation-check.v1",
                checked_at=datetime.now(timezone.utc).isoformat(),
                passed=manifest.get("passed") is True and not (changed or missing or added),
                protected_files_checked=len(manifest["files"]),
                original_baseline_rows=manifest["baseline_rows"],
                prior_tree_files=manifest["prior_tree_files"],
                changed_files=changed, missing_files=missing, added_prior_tree_files=added,
                initial_baseline_mismatches=manifest.get("initial_baseline_mismatches", []),
                credential_values_read=False, external_database_writes=0, supabase_ingestion="HOLD")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["snapshot", "verify"])
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.mode == "snapshot":
        value = capture()
        write_new(args.manifest, value)
    else:
        value = verify(json.loads(args.manifest.read_text(encoding="utf-8")))
        value["manifest_sha256"] = sha256(args.manifest)
        if args.output:
            write_new(args.output, value)
    print(json.dumps({key: value[key] for key in ("passed", "baseline_rows", "prior_tree_files", "unique_files",
                                                 "protected_files_checked", "original_baseline_rows") if key in value}))
    if not value["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
