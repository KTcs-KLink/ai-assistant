"""Prepare only the pinned release assets with confirmed team reuse evidence."""

import argparse
from io import StringIO
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from zipfile import ZipFile

from configure_team_mail import snapshot_directory
from prepare_local import APP, HERE, REVIEW, insert, read_json, seed, stage_forms, stage_sources, verified_file


SHA = re.compile(r"[0-9a-f]{64}\Z")


def approvals(rows, identity):
    result = {}
    for row in rows:
        key = row[identity]
        digest = row["sha256"]
        reference = row["reuse_reference"].strip()
        if key in result or not SHA.fullmatch(digest) or not reference or len(reference) > 500 or "\n" in reference:
            raise ValueError("Check the confirmed asset use entries")
        result[key] = (digest, reference)
    return result


def prepare(snapshot, bundle, evidence):
    directory, _ = snapshot_directory(snapshot)
    authority = read_json(evidence)
    forms = approvals(authority["forms"], "key")
    sources = approvals(authority["sources"], "sha256")
    if not forms and not sources:
        raise ValueError("No file is authorized for team use")
    manifest = read_json(APP / "demo-data/team-assets-manifest.json")
    catalog = read_json(APP / "server/data/public_forms/catalog.json")["files"]
    for key, (digest, _) in forms.items():
        if key not in catalog or catalog[key]["sha256"] != digest:
            raise ValueError("The allowed original form does not match the release")
        url = urlsplit(catalog[key]["source"])
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            raise ValueError("The form requires a verified publisher URL")
    with ZipFile(bundle) as archive:
        if sources:
            rows = verified_file(archive, manifest["files"], REVIEW + "active-sources.jsonl").splitlines()
            indexed = {json.loads(row)["source_file_sha256"] for row in rows}
            if set(sources) - indexed:
                raise ValueError("The allowed source original does not have an active index in this release")
        statements = StringIO()
        statements.write((HERE / "team_authorized_assets.sql").read_text(encoding="utf-8") + "\n")
        content = directory / "assets"
        if sources:
            sections, _, _ = stage_sources(archive, manifest, content, statements, sources)
        else:
            sections = 0
        stage_forms(archive, manifest["files"], content, statements, forms)
        for digest, (_, reference) in sources.items():
            statements.write(seed(insert("team_authorized_sources", digest, reference)))
        for key, (digest, reference) in forms.items():
            record = catalog[key]
            statements.write(seed(insert("team_authorized_forms", key, digest,
                                         record.get("title") or record["filename"], record["source"], reference)))
    (directory / "team-authorized-assets.sql").write_text(statements.getvalue(), encoding="utf-8")
    return len(forms), len(sources), sections


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    forms, documents, sections = prepare(args.snapshot, args.bundle, args.evidence)
    print(f"Prepared {forms} forms, {documents} source documents, and {sections} sections")
