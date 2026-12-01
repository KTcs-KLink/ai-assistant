"""Before/after evidence for approved changes to the local personal HR ledger."""

import json

from fastapi import HTTPException
from . import hr_preflight


SCHEMA = """CREATE TABLE IF NOT EXISTS hr_profile_change_check (
    item TEXT PRIMARY KEY REFERENCES hr_work_item(id),
    before_values TEXT NOT NULL,
    applied_at TEXT,
    reviewer TEXT
)"""
RETURN_SCHEMA = """CREATE TABLE IF NOT EXISTS hr_profile_change_return (
    item TEXT PRIMARY KEY REFERENCES hr_work_item(id),
    note TEXT NOT NULL, fields TEXT NOT NULL, returned_at TEXT NOT NULL
)"""
LABELS = {'address': '주소', 'phone': '연락처'}
RETURN_LABELS = {**LABELS, 'reason': '신청 사유'}


def record_return(conn, item, note, fields, at):
    note = note.strip() if note is not None else None
    if note is not None and (len(note) < 5 or hr_preflight.contains_private_contact_text(note)):
        raise HTTPException(422, '보완 사유는 개인정보와 키를 빼고 다섯 글자 이상 작성해 주세요.')
    if fields and not note:
        raise HTTPException(422, '보완할 항목과 함께 보완 사유를 작성해 주세요.')
    conn.execute("""INSERT INTO hr_profile_change_return VALUES (?,?,?,?)
        ON CONFLICT(item) DO UPDATE SET note=excluded.note,fields=excluded.fields,returned_at=excluded.returned_at""",
        (item, note or '', json.dumps(list(dict.fromkeys(fields))), at))


def return_feedback(conn, row):
    if row['status'] not in {'returned', 'draft'}:
        return None
    entry = conn.execute('SELECT * FROM hr_profile_change_return WHERE item=?', (row['id'],)).fetchone()
    if entry:
        keys = json.loads(entry['fields'])
        return dict(note=entry['note'] or None, fields=[dict(key=key, label=RETURN_LABELS[key]) for key in keys],
                    returned_at=entry['returned_at'])
    # Legacy returns remain editable, including after the first preview moves them to draft.
    event = conn.execute("""SELECT at FROM hr_work_event WHERE item=? AND state='returned' ORDER BY id DESC LIMIT 1""",
                         (row['id'],)).fetchone()
    if event or row['status'] == 'returned':
        return dict(note=None, fields=[], returned_at=event['at'] if event else row['updated_at'])
    return None


def requested(values):
    return {key: values[key] for key in LABELS if values.get(key)}


def current(conn, owner, keys):
    row = conn.execute("SELECT body FROM hr_work_data WHERE owner=? AND kind='profile'", (owner,)).fetchone()
    if row is None:
        raise HTTPException(409, '본인 시연 인사기록을 확인할 수 없어요.')
    profile = json.loads(row['body'])
    return {key: profile.get(key, '') for key in keys}


def snapshot(conn, item):
    return conn.execute('SELECT * FROM hr_profile_change_check WHERE item=?', (item,)).fetchone()


def remember(conn, item, before):
    conn.execute("""INSERT INTO hr_profile_change_check(item,before_values) VALUES (?,?)
        ON CONFLICT(item) DO UPDATE SET before_values=excluded.before_values""",
        (item, json.dumps(before, ensure_ascii=False, sort_keys=True)))


def verify_baseline(conn, row, changes):
    before = current(conn, row['owner'], changes)
    saved = snapshot(conn, row['id'])
    if saved is None:
        # Older submitted drafts did not record a previous snapshot.
        remember(conn, row['id'], before)
    elif json.loads(saved['before_values']) != before:
        raise HTTPException(409, '신청 후 등록 정보가 바뀌었어요. 작성 내용을 다시 확인해 주세요.')
    if before == changes:
        raise HTTPException(422, '등록된 정보와 같은 값이에요. 변경할 값으로 작성해 주세요.')


def apply(conn, identity, row, values, reviewer):
    from . import hr_work_store as store

    changes = requested(values)
    verify_baseline(conn, row, changes)
    updated = store.records(identity, 'profile', conn=conn)
    updated.update(changes)
    store.save_record(conn, identity['id'], 'profile', updated)
    if current(conn, identity['id'], changes) != changes:
        raise HTTPException(409, '승인한 값과 재조회한 값이 일치하지 않아 반영을 완료하지 못했어요.')
    conn.execute('UPDATE hr_profile_change_check SET applied_at=?,reviewer=? WHERE item=?',
                 (store.timestamp(), reviewer, row['id']))


def result(conn, row, *, employee):
    saved = snapshot(conn, row['id'])
    if saved is None:
        return None
    approved = requested(json.loads(row['fields']))
    before = json.loads(saved['before_values'])
    actual = current(conn, row['owner'], approved)
    applied = bool(saved['applied_at'])
    state = ('verified' if approved == actual else 'changed_since') if applied else (
        'stale' if before != actual else 'pending')
    changes = []
    for key, value in approved.items():
        change = dict(label=LABELS[key], changed=before.get(key, '') != value,
                      matches_now=value == actual[key] if applied else None)
        if employee:
            change.update(before=before.get(key, ''), requested=value)
            if applied:
                change['current'] = actual[key]
        changes.append(change)
    return dict(state=state, changes=changes, applied_at=saved['applied_at'],
                reviewer=saved['reviewer'] if not employee else None, source='시연 인사 원장')
