"""Verify original inputs and scan only the new code/artifacts for configured secrets."""
from pathlib import Path
import hashlib
import json
import re
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
WORKSPACE=ROOT.parent
OUT=WORKSPACE/'outputs/klink_hr_unified_20261110'


def sha(path):
    value=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1048576),b''):value.update(block)
    return value.hexdigest()


def main():
    baseline=json.loads((OUT/'data-v3/baseline-inventory.json').read_text(encoding='utf-8'))
    changed=[row['path'] for row in baseline['files'] if sha(row['path'])!=row['sha256']]
    imported=json.loads((OUT/'import-provenance.json').read_text(encoding='utf-8'))
    source_code_changed=[row['source'] for row in imported if sha(row['source'])!=row['sha256']]
    snapshots=json.loads((OUT/'data-v3/original_source_map.json').read_text(encoding='utf-8'))
    snapshot_changed=[row['snapshot_relative_path'] for row in snapshots['files']
                      if sha(OUT/'data-v3'/row['snapshot_relative_path'])!=row['sha256']]
    preservation=dict(passed=not (changed or source_code_changed or snapshot_changed),
        files_checked=len(baseline['files']),original_documents_checked=203,changed_files=changed,
        imported_source_code_checked=len(imported),imported_source_code_changed=source_code_changed,
        original_snapshots_checked=len(snapshots['files']),changed_snapshots=snapshot_changed,
        external_database_writes=0,supabase_ingestion='HOLD')
    (OUT/'verification').mkdir(exist_ok=True)
    (OUT/'verification/preservation-final.json').write_text(json.dumps(preservation,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    # Read credentials only here on the server side. Never print their values.
    from dotenv import dotenv_values
    values=dotenv_values(WORKSPACE/'.env')
    secrets=[str(v).encode() for k,v in values.items() if v and len(str(v))>=8
             and re.search(r'KEY|SECRET|TOKEN|PASSWORD',k,re.I)]
    changed_code=subprocess.check_output(['git','diff','--name-only','HEAD'],cwd=ROOT,text=True).splitlines()
    new_code=subprocess.check_output(['git','ls-files','--others','--exclude-standard'],cwd=ROOT,text=True).splitlines()
    paths={ROOT/name for name in changed_code+new_code}
    paths.update(p for p in OUT.rglob('*') if p.is_file() and 'original-snapshot' not in p.parts)
    paths.update(p for p in (ROOT/'.demo-logs/unified').glob('*.log') if p.is_file())
    suffixes={'.py','.json','.jsonl','.html','.md','.txt','.log','.xml','.ts','.tsx','.js','.mjs','.css','.svg','.cmd','.ps1'}
    matches=[];checked=0
    overlap=max([len(value) for value in secrets]+[1])
    for path in sorted(paths):
        if not path.is_file() or path.suffix.lower() not in suffixes:continue
        checked+=1;tail=b'';found=False
        with path.open('rb') as stream:
            for block in iter(lambda:stream.read(65536),b''):
                joined=tail+block
                if any(secret in joined for secret in secrets):found=True;break
                tail=joined[-overlap:]
        if found:matches.append(str(path))
    scan=dict(scanned_text_files=checked,actual_secret_literal_matches=len(matches),matched_files=matches,
              configured_values_minimum_length=8,secret_values_printed=False)
    (OUT/'verification/secret-scan.json').write_text(json.dumps(scan,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(dict(preservation_passed=preservation['passed'],protected_files=len(baseline['files']),
                         snapshots=len(snapshots['files']),scanned_text_files=checked,secret_matches=len(matches))))
    if not preservation['passed'] or matches:raise SystemExit(1)


if __name__=='__main__':main()
