"""One-time removal of old D01-07 fixture rows in this isolated local checkout."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
VERSION = 'welfare-originals-20261124-v2'


def retire(db_path, workspace):
    db_path, workspace = Path(db_path).resolve(), Path(workspace).resolve()
    if not db_path.is_relative_to(workspace) or db_path.name != 'personal.sqlite3':
        raise ValueError('Refusing a database outside the explicitly selected local workspace')
    if not db_path.is_file():
        return dict(applied=False, reason='no_local_database')
    with sqlite3.connect(db_path) as conn:
        conn.execute('PRAGMA foreign_keys=ON')
        conn.execute('CREATE TABLE IF NOT EXISTS hr_welfare_migration(version TEXT PRIMARY KEY, at TEXT NOT NULL)')
        if conn.execute('SELECT 1 FROM hr_welfare_migration WHERE version=?', (VERSION,)).fetchone():
            return dict(applied=False, reason='already_retired')
        conn.execute('BEGIN IMMEDIATE')
        def remove(sql):
            cursor = conn.execute(sql)
            return cursor.rowcount
        counts = dict(
            events=remove("DELETE FROM hr_work_event WHERE item IN (SELECT id FROM hr_work_item WHERE template='benefit_request')"),
            applications=remove("DELETE FROM hr_work_item WHERE template='benefit_request'"),
            evidence=remove("DELETE FROM hr_work_evidence WHERE kind='benefit'"),
            programs=remove("DELETE FROM hr_work_data WHERE kind='benefits'"),
        )
        conn.execute('INSERT INTO hr_welfare_migration VALUES (?,?)', (VERSION, datetime.now(timezone.utc).isoformat()))
    return dict(applied=True, deleted=counts, scope='old_welfare_fixture_rows_only', other_domains_unchanged=True)


def main():
    if ROOT.name != 'klink-hr-d01-07-20261124':
        raise SystemExit('This cleanup is restricted to the isolated D01-07 checkout.')
    result = retire(ROOT / '.demo-logs/unified/personal/personal.sqlite3', ROOT)
    old_file = (ROOT / '.demo-logs/unified-8907/demo/welfare-demo-proof.txt').resolve()
    if not old_file.is_relative_to(ROOT.resolve()):
        raise SystemExit('Unexpected fixture path')
    result['sample_file_removed'] = old_file.is_file()
    old_file.unlink(missing_ok=True)
    out = ROOT.parent / 'outputs/klink_hr_d01_07_real_20261124'
    out.mkdir(parents=True, exist_ok=True)
    (out / 'fixture-retirement.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
