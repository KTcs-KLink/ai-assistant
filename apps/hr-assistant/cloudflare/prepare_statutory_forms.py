"""Stage pinned copies of the two verified government rule attachments for team download."""

import argparse
from contextlib import nullcontext
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from prepare_local import APP, HERE, insert, read_json, seed, staged_asset, verified_file


VERIFIED = {
    "domestic_travel_expense": "https://law.go.kr/LSW/flDownload.do?flSeq=148728343",
    "purchase_requisition": "https://www.yeonsu.go.kr/UpFiles/board_78/%EC%97%B0%EC%88%98%EA%B5%AC%EB%B3%B4_%EC%A0%9C1363%ED%98%B8.pdf",
}


def stage(snapshot, bundle=None):
    directory = snapshot.resolve()
    if not directory.is_relative_to(HERE / ".local") or read_json(directory / "wrangler.json")["vars"]["KLINK_RUNTIME_SCOPE"] != "TEAM_CLOUD_DEMO":
        raise ValueError("Choose the existing Workers team snapshot")
    forms = read_json(APP / "server/data/public_forms/catalog.json")["files"]
    pin = read_json(APP / "demo-data/team-assets-manifest.json")["files"]
    output = directory / "statutory-forms.sql"
    archive_context = ZipFile(bundle) if bundle is not None else nullcontext()
    with archive_context as archive, output.open("w", encoding="utf-8", newline="\n") as statements:
        for key, source in VERIFIED.items():
            record = forms[key]
            if record["source"] != source:
                raise ValueError(f"The verified publisher version changed: {key}")
            filename = record["filename"]
            member = f"forms/server/data/public_forms/{filename}"
            if not filename.endswith(".pdf") or pin[member]["sha256"] != record["sha256"]:
                raise ValueError(f"The verified form digest changed: {key}")
            if archive is not None:
                data = verified_file(archive, pin, member)
            else:
                data = (APP / "demo-data/statutory-forms" / filename).read_bytes()
                if sha256(data).hexdigest() != record["sha256"]:
                    raise ValueError(f"The repository form digest changed: {key}")
            if not data.startswith(b"%PDF-"):
                raise ValueError(f"Expected a law or rule attachment: {key}")
            path = staged_asset(directory / "assets", "forms", filename, data, record["sha256"])
            statements.write(seed(insert("hr_original_forms", key, filename, record["sha256"], len(data), "application/pdf", path)))
    return len(VERIFIED)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("bundle", type=Path, nargs="?")
    args = parser.parse_args()
    print(f"Staged {stage(args.snapshot, args.bundle)} verified rule attachments")
