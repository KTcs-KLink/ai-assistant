"""Link a signed-in employee's appointment to the existing local HR inquiry queue."""

import sqlite3
import unicodedata

from fastapi import HTTPException

from server import hr_preflight
from . import automation, store


PERSONAL_CASES = """SELECT k.id,k.body,k.state,k.reply,k.team,k.updated_at,i.item
    FROM appointment_inquiries i JOIN cases k ON k.id=i.case_id WHERE k.owner=?"""
CATEGORY = "규정 문의"  # Existing route to the HR operations queue.


def listing(identity):
    try:
        return store.rows(PERSONAL_CASES + " ORDER BY k.updated_at DESC,k.id", ("appointment:" + identity["id"],))
    except sqlite3.Error:
        raise HTTPException(503, "발령 문의함을 연결하지 못했어요. 잠시 뒤 다시 확인해 주세요.") from None


def create(identity, plan, submission, body):
    body = unicodedata.normalize("NFKC", body).strip()
    if not 5 <= len(body) <= 1500 or hr_preflight.contains_private_contact_text(body):
        raise HTTPException(422, "개인정보나 키를 빼고 문의 내용을 다섯 글자 이상 적어 주세요.")
    owner = "appointment:" + identity["id"]
    try:
        with store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            query = PERSONAL_CASES + " AND i.item=? AND i.submission=?"
            keys = owner, plan["id"], submission
            existing = conn.execute(query, keys).fetchone()
            if existing:
                if existing["body"] != body:
                    raise HTTPException(409, "이미 접수된 문의와 내용이 달라요. 새 문의로 등록해 주세요.")
                return dict(existing)
            case_id = automation.insert_case(conn, owner, identity["username"],
                                             "인사발령 문의 · " + plan["effective_on"], CATEGORY, body)
            conn.execute("INSERT INTO appointment_inquiries VALUES (?,?,?,?)",
                         (case_id, plan["id"], submission, identity["username"]))
            automation.route_case(conn, case_id)
            return dict(conn.execute(query, keys).fetchone())
    except sqlite3.Error:
        raise HTTPException(503, "발령 문의를 저장하지 못했어요. 잠시 뒤 다시 시도해 주세요.") from None
