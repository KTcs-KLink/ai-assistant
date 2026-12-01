"""Copy the 203 verified source binaries into the new sidecar; never moves them."""
import json
from pathlib import Path
import shutil
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from server.hr_unified_data import WORKSPACE, DATA, read_jsonl, file_sha


def main():
    output = DATA.parent / "data-v2"
    snapshot = output / "original-snapshot"
    snapshot.mkdir(parents=True, exist_ok=True)
    records = []
    source = WORKSPACE / "outputs/kepco_parsed_normalized_20261025/data/documents.jsonl"
    for index, document in enumerate(read_jsonl(source), 1):
        original = Path(document["original_local_path"])
        expected = document["unit_file_sha256"]
        if file_sha(original) != expected:
            raise ValueError("Original source hash mismatch: " + document["unit_id"])
        suffix = document["format"].lower()
        if suffix not in {"pdf", "hwp", "hwpx"}:
            raise ValueError("Unsupported source binary format")
        target = snapshot / (document["unit_id"] + "." + suffix)
        if target.exists():
            if file_sha(target) != expected:
                raise ValueError("Existing snapshot mismatch; do not overwrite")
        else:
            shutil.copyfile(original, target)
        if file_sha(target) != expected:
            raise ValueError("Copied binary hash mismatch")
        records.append(dict(unit_id=document["unit_id"], document_title=document["list_title"],
                            original_path=str(original), snapshot_relative_path=str(target.relative_to(output)).replace("\\", "/"),
                            sha256=expected, bytes=target.stat().st_size, original_and_copy_hash_match=True))
        if index % 50 == 0:
            print(json.dumps(dict(stage="original_snapshot", copied_and_hash_verified=index)), flush=True)
    assert len(records) == 203
    result = dict(source_documents=203, total_bytes=sum(row["bytes"] for row in records), files=records,
                  source_action="COPY_READ_ONLY_ORIGINALS_PRESERVED", runtime_original_path_switch_performed=False,
                  keys_or_env_copied=False, human_approved=False, ktcs_applicable=False)
    path = output / "original_source_map.json"
    if path.exists() and json.loads(path.read_text(encoding="utf-8")) != result:
        raise ValueError("Existing source map mismatch; preserve the previous revision")
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key:value for key,value in result.items() if key != "files"}), flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
