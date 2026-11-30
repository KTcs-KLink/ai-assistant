"""Retain notices from the actual installed wheels, including PDFium dependencies.

Run again with the exact target OS/build interpreter when preparing a release.
This is a bounded PDF/font inventory, not a license audit of the whole product.
"""
from __future__ import annotations

import hashlib
import html
import importlib.metadata as metadata
import json
from pathlib import Path
import platform
import shutil

ROOT = Path(__file__).resolve().parents[1]
DESTINATION = ROOT / "licenses" / "pdf-runtime"
SOURCES = {
    "pypdf": ("BSD-3-Clause", "https://github.com/py-pdf/pypdf"),
    "pypdfium2": ("Apache-2.0 OR BSD-3-Clause; bundled dependency notices", "https://pypdfium2.readthedocs.io/en/stable/readme.html#licensing"),
    "reportlab": ("BSD-3-Clause", "https://docs.reportlab.com/developerfaqs/#13-licensing"),
    "Pillow": ("MIT-CMU; bundled dependency notices", "https://github.com/python-pillow/Pillow"),
    "charset-normalizer": ("MIT", "https://github.com/jawah/charset_normalizer"),
}


def main():
    packages = []
    for name, (license_name, url) in SOURCES.items():
        distribution = metadata.distribution(name)
        files = []
        for item in distribution.files or []:
            if not any(word in str(item).lower() for word in ("license", "copyright", "notice")):
                continue
            if ".." in item.parts:
                raise ValueError("Unexpected package notice path")
            original = Path(distribution.locate_file(item))
            if not original.is_file():
                continue
            target = DESTINATION / name / str(item)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(original, target)
            blob = target.read_bytes()
            files.append(dict(path=target.relative_to(DESTINATION).as_posix(), bytes=len(blob),
                              sha256=hashlib.sha256(blob).hexdigest()))
        if not files:
            raise ValueError("No license notices found for " + name)
        packages.append(dict(name=name, version=distribution.version, license=license_name, source=url, files=files))
    fonts = []
    for name, source, files in [
        ("Nanum Gothic", "https://github.com/google/fonts/tree/1c96438dec81b2b5078557d91315e31fb29b9462/ofl/nanumgothic",
         [ROOT/"operations/pdf_assets/fonts/nanumgothic/OFL.txt", ROOT/"operations/pdf_assets/fonts/nanumgothic/source.json"]),
        ("Pretendard", "https://github.com/orioncactus/pretendard", [ROOT/"web/public/fonts/OFL-Pretendard.txt"]),
    ]:
        records = []
        for original in files:
            target = DESTINATION / name.replace(" ", "-") / original.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(original, target)
            records.append(dict(path=target.relative_to(DESTINATION).as_posix(), sha256=hashlib.sha256(target.read_bytes()).hexdigest()))
        fonts.append(dict(name=name, license="OFL-1.1", source=source, files=records))
    manifest = dict(scope="PDF runtime and shipped Korean fonts only", platform=platform.platform(),
                    packages=packages, fonts=fonts, commercial_release_approved=False,
                    target_build_notice_recheck_required=True)
    (DESTINATION/"manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    cards = []
    for row in packages+fonts:
        links=" · ".join(f'<a href="{html.escape(f["path"])}">{html.escape(Path(f["path"]).name)}</a>' for f in row["files"])
        cards.append(f'<article><h2>{html.escape(row["name"])} {html.escape(row.get("version",""))}</h2><p>{html.escape(row["license"])}</p><p><a href="{html.escape(row["source"])}">공식 출처</a></p><div>{links}</div></article>')
    page='''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>K:LINK PDF·폰트 오픈소스 고지</title><style>body{font:15px/1.7 system-ui,sans-serif;color:#34343e;max-width:980px;margin:40px auto;padding:0 24px}h1{font-size:27px}article{padding:18px 0;border-top:1px solid #ddd}h2{font-size:19px}a{color:#a91d30}article div{font-size:12px;overflow-wrap:anywhere}</style>
<h1>PDF·폰트 오픈소스 고지</h1><p>문서 생성·읽기·스캔 처리에 사용되는 도구와 한글 폰트의 저작권 및 라이선스 원문입니다. 공개 원본 서식의 출처·적용 범위는 서식 보관함에서 확인할 수 있습니다.</p>'''+"".join(cards)+"</html>"
    (DESTINATION/"index.html").write_text(page, encoding="utf-8")
    public = ROOT/"web/public/notices/pdf-runtime"
    shutil.copytree(DESTINATION, public, dirs_exist_ok=True)
    print(json.dumps(dict(packages=len(packages),fonts=len(fonts),notices=sum(len(p["files"]) for p in packages),platform=manifest["platform"])))


if __name__ == "__main__":
    main()
