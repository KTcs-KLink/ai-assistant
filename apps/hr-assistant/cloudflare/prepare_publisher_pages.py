"""Generate link-only SQL from publisher PDF text comparisons."""

import argparse
import ast
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from prepare_local import APP, HERE, insert, publisher_keys, read_json
from prepare_team_demo import seed


def publisher_pages(audit):
    catalog = read_json(APP / "server/data/public_forms/catalog.json")["files"]
    module = ast.parse((APP / "server/hr_public_forms.py").read_text(encoding="utf-8"))
    titles = next(ast.literal_eval(node.value) for node in module.body if isinstance(node, ast.Assign)
                  and any(isinstance(target, ast.Name) and target.id == "FILE_TITLES" for target in node.targets))
    seen = set()
    for row in audit["remaining_forms"]:
        if row["status"] != "publisher_page_text_matches":
            continue
        key = row["key"]
        pages = row["matched_pages"]
        if key in publisher_keys() or key in seen or not pages or any(type(p) is not int or p < 1 for p in pages):
            raise ValueError(f"Invalid publisher page match: {key}")
        record = catalog[key]
        if row["source"] != record["source"] or row["filename"] != record["filename"]:
            raise ValueError(f"Publisher catalogue changed: {key}")
        source = urlsplit(record["source"])
        if source.scheme != "https" or not source.hostname or source.username or source.password:
            raise ValueError(f"Invalid publisher URL: {key}")
        url = urlunsplit(source._replace(fragment=f"page={pages[0]}"))
        label = str(pages[0]) if len(pages) == 1 else ", ".join(map(str, pages))
        seen.add(key)
        yield key, record.get("title") or titles.get(key) or row["filename"], url, label


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = list(publisher_pages(read_json(args.audit)))
    sql = (HERE / "team_schema.sql").read_text(encoding="utf-8") + "\n"
    sql += "".join(seed(insert("team_form_pages", *row)) for row in rows)
    args.output.write_text(sql, encoding="utf-8")
    print(f"{len(rows)} verified publisher page links")
