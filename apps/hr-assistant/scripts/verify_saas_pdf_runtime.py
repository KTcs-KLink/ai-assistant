"""Read-only evidence for the bounded PDF/font migration, never legal approval."""
from __future__ import annotations

import ast
import hashlib
import importlib.metadata as metadata
import importlib.util
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from operations.pdf_runtime import FONT_PATH, FONT_SHA256, korean_font
from operations.business_api import catalog


def imports(path):
    result=[]
    for node in ast.walk(ast.parse(path.read_text(encoding='utf-8-sig'))):
        names=[alias.name for alias in node.names] if isinstance(node,ast.Import) else [node.module or ''] if isinstance(node,ast.ImportFrom) else []
        for name in names:
            if name.split('.')[0] in {'fitz','pymupdf'}:
                result.append(dict(path=path.relative_to(ROOT).as_posix(),line=node.lineno,library=name))
    return result


def main():
    violations=[]
    for folder in ['server','operations']:
        for path in (ROOT/folder).rglob('*.py'):
            if any(part in path.parts for part in ['.venv','tests','__pycache__']) or path.name.startswith('test_'):
                continue
            violations.extend(imports(path))
    offline=[row for path in (ROOT/'scripts').glob('*.py') for row in imports(path)]
    environment_clear=all(importlib.util.find_spec(name) is None for name in ['fitz','pymupdf'])
    notice_root=ROOT/'licenses/pdf-runtime'
    manifest=json.loads((notice_root/'manifest.json').read_text(encoding='utf-8'))
    notice_errors=[]
    for package in manifest['packages']:
        if metadata.version(package['name'])!=package['version']:
            notice_errors.append(package['name']+': installed version changed')
    for item in manifest['packages']+manifest['fonts']:
        for row in item['files']:
            for base in [notice_root,ROOT/'web/public/notices/pdf-runtime']:
                path=base/row['path']
                if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=row['sha256']:
                    notice_errors.append(str(path.relative_to(ROOT)))
    korean_font()
    boundaries=catalog()
    result=dict(scope='Application runtime PDF imports, replacement packages and retained notices',
                runtime_import_violations=violations,environment_has_no_pymupdf=environment_clear,
                runtime_versions={name:metadata.version(name) for name in ['pypdf','pypdfium2','reportlab','Pillow']},
                font_sha256=hashlib.sha256(FONT_PATH.read_bytes()).hexdigest(),font_expected_sha256=FONT_SHA256,
                notice_errors=notice_errors,historical_offline_scripts_using_old_engine=offline,
                historical_scripts_excluded_from_service_runtime=True,
                hr_assistant_flow_change_intended=False,
                business_api_declared_external_database_writes=boundaries['external_database_writes'],
                business_api_database_ingestion=boundaries['database_ingestion'],
                legal_review='REQUIRED',commercial_release_approved=False)
    result['technical_checks_passed']=not violations and environment_clear and not notice_errors
    out=ROOT.parent/'outputs/klink_saas_compatibility_20261122';out.mkdir(exist_ok=True)
    (out/'pdf-runtime-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if result['technical_checks_passed'] else 1


if __name__=='__main__':raise SystemExit(main())
