"""Prepare a loopback-only Workers snapshot using the pinned 8890 release."""

import argparse
import ast
from hashlib import sha256
import hmac
import json
from pathlib import Path
import secrets
import shutil
import tempfile
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
APP = HERE.parent
REVIEW = "rag/outputs/klink_hr_review_expansion_20261119/data/"
LIMIT = 25 * 1024 * 1024
MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".hwp": "application/x-hwp",
    ".hwpx": "application/hwp+zip",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def publisher_keys():
    module = ast.parse((APP / "server/hr_public_forms.py").read_text(encoding="utf-8"))
    for statement in module.body:
        if isinstance(statement, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "PUBLISHER_DOWNLOADS" for target in statement.targets
        ):
            return ast.literal_eval(statement.value.args[0])
    raise RuntimeError("Existing publisher route list missing")


def verified_file(archive, pin, name):
    expected = pin[name]
    data = archive.read(name)
    if len(data) != expected["bytes"] or sha256(data).hexdigest() != expected["sha256"]:
        raise ValueError(f"Release bytes changed: {name}")
    return data


def staged_asset(root, category, name, content, expected_hash):
    suffix = Path(name).suffix.lower()
    if suffix not in MEDIA_TYPES or len(content) > LIMIT:
        raise ValueError(f"Unsupported Workers asset: {name}")
    relative = f"__private/{category}/{expected_hash}{suffix}"
    destination = root / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(content)
    return "/" + relative


def quote(value):
    if isinstance(value, int):
        return str(value)
    if value is None:
        return "NULL"
    if "\0" in value:
        raise ValueError("NUL in SQL data")
    return "'" + value.replace("'", "''") + "'"


def insert(table, *values):
    return f"INSERT INTO {table} VALUES ({', '.join(map(quote, values))});\n"


def seed(statement):
    return statement.replace("INSERT INTO ", "INSERT OR IGNORE INTO ", 1)


def stage_forms(archive, pin, build, output, selected=None):
    catalog = read_json(APP / "server/data/public_forms/catalog.json")["files"]
    for key, row in catalog.items():
        if selected is not None and key not in selected:
            continue
        filename = row["filename"]
        member = f"forms/server/data/public_forms/{filename}"
        if pin[member]["sha256"] != row["sha256"]:
            raise ValueError(f"Form catalogue changed: {key}")
        data = verified_file(archive, pin, member)
        path = staged_asset(build, "forms", filename, data, row["sha256"])
        statement = insert("hr_original_forms", key, filename, row["sha256"], len(data),
                           MEDIA_TYPES[Path(filename).suffix.lower()], path)
        output.write(statement if selected is None else seed(statement))
    return len(catalog) if selected is None else len(selected)


def stage_sources(archive, manifest, build, output, selected=None):
    pin = manifest["files"]
    entries = verified_file(archive, pin, REVIEW + "active-sources.jsonl").splitlines()
    windows = verified_file(archive, pin, REVIEW + "review-windows.jsonl").splitlines()
    if len(entries) != manifest["sources"]:
        raise ValueError("Active-source count does not match the release profile")
    original_files = {}
    for name, file in pin.items():
        if name.startswith("rag/source-originals/") and Path(name).suffix.lower() in MEDIA_TYPES:
            original_files.setdefault(file["sha256"], name)
    staged = {}
    count = 0
    for line in entries:
        row = json.loads(line)
        body = row["text"]
        digest = sha256(body.encode("utf-8")).hexdigest()
        source_hash = row["source_file_sha256"]
        if selected is not None and source_hash not in selected:
            continue
        if (row["company"] != "KEPCO" or row["answer_eligible"] is not True or row["review_only"] is not False
                or digest != row["sha256"] or source_hash not in original_files):
            raise ValueError(f"Source failed the release evidence checks: {row['id']}")
        if source_hash not in staged:
            member = original_files[source_hash]
            data = verified_file(archive, pin, member)
            path = staged_asset(build, "sources", member, data, source_hash)
            staged[source_hash] = path
            file_row = insert("hr_source_files", source_hash, len(data), MEDIA_TYPES[Path(member).suffix.lower()], path)
            output.write(file_row if selected is None else seed(file_row))
        source_row = insert("hr_sources", row["id"], row["title"], row["section"],
                            row["version"], body, digest, source_hash, int(row["original_text_layer_verified"]))
        output.write(source_row if selected is None else seed(source_row))
        heading = row["title"] + " " + row["section"]
        if selected is None:
            output.write(insert("hr_source_search", row["id"], heading, body))
        else:
            values = ", ".join(quote(value) for value in (row["id"], heading, body))
            output.write("INSERT INTO hr_source_search SELECT " + values +
                         " WHERE NOT EXISTS (SELECT 1 FROM hr_source_search WHERE id=" + quote(row["id"]) + ");\n")
        count += 1
    if selected is not None and set(staged) != set(selected):
        raise ValueError("An allowed original has no active sections in this release")
    return count, len(windows), len(staged)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--web-dist", type=Path, help="Built React assets for the current HR portal")
    args = parser.parse_args()

    local_root = HERE / ".local"
    local_root.mkdir(exist_ok=True)
    snapshot = Path(tempfile.mkdtemp(prefix="release-", dir=local_root))
    assets = snapshot / "assets"
    if args.web_dist is not None:
        if not (args.web_dist / "index.html").is_file() or (args.web_dist / "__private").exists():
            raise ValueError("Point --web-dist to the HR frontend build")
        shutil.copytree(args.web_dist, assets)
    else:
        assets.mkdir()
    manifest = read_json(APP / "demo-data/team-assets-manifest.json")
    pepper = secrets.token_hex(32)
    accounts = []
    with ZipFile(args.bundle) as archive, (snapshot / "seed.sql").open("w", encoding="utf-8", newline="\n") as output:
        output.write((HERE / "schema.sql").read_text(encoding="utf-8") + "\n")
        forms = stage_forms(archive, manifest["files"], assets, output)
        sources, windows, originals = stage_sources(archive, manifest, assets, output)
        for username, display_name, role in (("hr.a", "인사담당자 시연", "hr_staff"),
                                              ("hr.b", "일반 사용자 시연", "employee")):
            password = secrets.token_urlsafe(24)
            digest = hmac.new(pepper.encode(), f"password:{username}:{password}".encode(), "sha256").hexdigest()
            output.write(insert("demo_accounts", username, display_name, role, digest))
            accounts.append(dict(username=username, password=password))

    (snapshot / "local-accounts.json").write_text(json.dumps(accounts), encoding="utf-8")
    (snapshot / ".dev.vars").write_text(f"AUTH_PEPPER={pepper}\n", encoding="ascii")
    configuration = {
        "name": "klink-hr-local-verification",
        "main": "../../worker.mjs",
        "compatibility_date": "2026-11-30",
        "workers_dev": False,
        "preview_urls": False,
        "assets": {"directory": "./assets", "binding": "ASSETS", "run_worker_first": True},
        "d1_databases": [{"binding": "DB", "database_name": "klink-hr-local",
                          "database_id": "00000000-0000-4000-8000-000000000001"}],
    }
    (snapshot / "wrangler.json").write_text(json.dumps(configuration, indent=2), encoding="utf-8")
    print(json.dumps({"directory": str(snapshot), "scope": "local_only", "forms": forms,
                      "sources": sources, "source_files": originals,
                      "review_window_rows": windows, "baseline_vector_windows": manifest["vector_windows"]},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
