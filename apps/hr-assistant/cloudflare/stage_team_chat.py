"""Stage the 8890 chat frontend in an existing team Worker snapshot."""

import argparse
import json
from pathlib import Path
import shutil


def stage(snapshot: Path, dist: Path) -> int:
    config = json.loads((snapshot / "wrangler.json").read_text(encoding="utf-8"))
    if config["vars"].get("KLINK_RUNTIME_SCOPE") != "TEAM_CLOUD_DEMO":
        raise ValueError("Select the team Worker snapshot.")
    assets = (snapshot / config["assets"]["directory"]).resolve()
    if not assets.is_relative_to(snapshot.resolve()) or not assets.is_dir():
        raise ValueError("The snapshot's asset directory must be inside the snapshot.")

    index = dist / "index.html"
    if '/assets/index-' not in index.read_text(encoding="utf-8"):
        raise ValueError("Build the 8890 web frontend with npm run build first.")
    bundles = sorted(path for path in (dist / "assets").iterdir()
                     if path.is_file() and path.suffix in {".js", ".css"})
    if not bundles:
        raise ValueError("The web build does not contain JavaScript and CSS bundles.")
    ui_files = [(path, "assets/" + path.name) for path in bundles]
    ui_files += [(dist / name, name) for name in (
        "favicon.svg", "fonts/fonts.css", "fonts/PretendardVariable.woff2", "fonts/OFL-Pretendard.txt",
    )]
    for source, name in ui_files:
        target = assets / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    shutil.copy2(index, assets / "assistant-app.html")
    return len(ui_files) + 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("web_dist", type=Path)
    arguments = parser.parse_args()
    print(f"Staged {stage(arguments.snapshot, arguments.web_dist)} chat UI files.")
