"""Local HR request metadata, timings and operator review."""
from __future__ import annotations

import csv
import io
import json
import logging
import math
import re
import sqlite3
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from . import meter, store


LOG = logging.getLogger(__name__)
ROOT = "/api/benefits/hr"
PATHS = {
    ROOT+"/answer": "answer",
    ROOT+"/chat-preflight": "guardrail",
    ROOT+"/assistant-route": "router",
    ROOT+"/leave-balance": "employee",
    ROOT+"/calculation-chat": "calculation",
    ROOT+"/work/form-draft": "form",
    ROOT+"/work/attachment": "attachment",
    ROOT+"/work/preview": "preview",
}
STAGES = {"intent", "planning", "retrieval", "evidence_check", "draft", "source_comparison",
          "draft_recheck", "personal_tool", "employee_db", "calculation", "document_read", "form_fill"}
CODE = re.compile(r"^[a-zA-Z0-9_.:-]{1,100}$")
SOURCE = re.compile(r"^HF-[a-f0-9]{8,64}$")
TRACE_JOIN = """SELECT t.id,t.at,t.day,t.kind,t.session_tag,t.status,t.elapsed_ms,t.mode,
    t.outcome,t.details,t.starred,t.meter_id,r.model,r.input_tokens,r.output_tokens,r.cost_usd,
    r.call_count,r.usage_complete,q.state AS review_state,q.score AS score
    FROM ai_traces t LEFT JOIN requests r ON r.id=t.meter_id
    LEFT JOIN ai_trace_reviews q ON q.trace_id=t.id"""


def init():
    with store.connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS ai_traces(
          id TEXT PRIMARY KEY, at TEXT NOT NULL, day TEXT NOT NULL, kind TEXT NOT NULL,
          session_tag TEXT, status INTEGER NOT NULL, elapsed_ms INTEGER NOT NULL,
          mode TEXT NOT NULL, outcome TEXT, details TEXT NOT NULL, meter_id TEXT REFERENCES requests(id),
          starred INTEGER NOT NULL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS ai_trace_day ON ai_traces(day,at);
        CREATE INDEX IF NOT EXISTS ai_trace_session ON ai_traces(session_tag,at);
        CREATE TABLE IF NOT EXISTS ai_trace_reviews(
          trace_id TEXT PRIMARY KEY REFERENCES ai_traces(id), state TEXT NOT NULL,
          score INTEGER, note TEXT NOT NULL DEFAULT '', reviewer TEXT,
          revision INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL);
        """)


def kind_for(path, method):
    if method == "GET" and path == ROOT+"/evidence":
        return "retrieval"
    if method == "POST":
        if re.fullmatch(ROOT+r"/work/items/[a-f0-9]{32}/submit", path):
            return "submission"
        return PATHS.get(path)
    return None


def code(value):
    return value if isinstance(value, str) and CODE.fullmatch(value) else None


def reported_spans(value):
    if not isinstance(value, str) or len(value)>8192:
        return []
    try:
        raw = json.loads(value)
    except ValueError:
        return []
    result = []
    for span in raw[:32] if isinstance(raw, list) else []:
        if not isinstance(span, dict) or span.get("stage") not in STAGES:
            continue
        if any(type(span.get(key)) is not int or not 0<=span[key]<=570000
               for key in ("id","start_ms","duration_ms")):
            continue
        parent = span.get("parent")
        result.append(dict(id=span["id"],parent=parent if type(parent) is int and 0<parent<span["id"] else None,
            stage=span["stage"],start_ms=span["start_ms"],duration_ms=span["duration_ms"],
            status="error" if span.get("status")=="error" else "ok"))
    return result


def capture_response(request, headers, body):
    """Read only allowlisted response metadata. Never retain the response body."""
    if kind_for(request.url.path, request.method) is None:
        return
    body = body if isinstance(body, dict) else {}
    local = body.get("local_response") or {}
    outcome = body.get("status") or body.get("action") or body.get("kind")
    if request.url.path.endswith("/chat-preflight"):
        answer = body.get("answer") or {}
        local = answer.get("local_response") or {} if isinstance(answer, dict) else {}
        outcome = "local_response" if body.get("hit") is True else "continue"
    calls = body.get("provider_calls")
    count = body.get("llm_calls")
    meta = {
        "outcome": code(outcome),
        "validation": code(body.get("validation")),
        "guard_rule": code(local.get("rule_id")) if isinstance(local, dict) else None,
        "answer_method": code(body.get("answer_method")),
        "model_calls": len(calls) if isinstance(calls, list) else count if type(count) is int and 0<=count<=32 else None,
        "spans": reported_spans(headers.get("X-Klink-Core-Spans")),
    }
    sources = body.get("sources")
    if body.get("company") == "KEPCO" and isinstance(sources, list):
        meta["source_ids"] = [row["id"] for row in sources[:12] if isinstance(row, dict)
                              and isinstance(row.get("id"), str) and SOURCE.fullmatch(row["id"])]
    prompt = body.get("prompt_metadata")
    if isinstance(prompt, dict):
        meta["prompt_version"] = code(prompt.get("version"))
    meta["prompt_variant"] = code(body.get("operator_prompt_variant"))
    request.state.ai_trace_receipt = meta


def save(kind, elapsed_ms, request, response):
    if kind is None:
        return
    from server.benefits_api import COOKIE

    token = request.cookies.get(COOKIE, "")
    tag = "S-"+store.hash_token("ai-session:"+token)[:16] if 24<=len(token)<=128 else None
    meta = getattr(request.state, "ai_trace_receipt", {})
    status = response.status_code
    mode = response.headers.get("X-Klink-Execution-Mode")
    ledger = response.headers.get("X-Klink-Meter-Id")
    meter_id = ledger if ledger and re.fullmatch(r"REQ-[a-f0-9]{12}", ledger) else None
    if mode not in {"local","cache","db-lookup"}:
        mode = "rag" if meter_id else "code" if kind not in {"answer","attachment"} else "unknown"
    if mode in {"local","cache","db-lookup","code"} and meta.get("model_calls") is None:
        meta["model_calls"] = 0
    try:
        with store.connect() as conn:
            conn.execute("""INSERT INTO ai_traces(id,at,day,kind,session_tag,status,elapsed_ms,mode,outcome,details,meter_id)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (store.uid("TRC"), datetime.now(timezone.utc).isoformat(timespec="milliseconds"), str(meter.local_day()),
                 kind,tag,status,elapsed_ms,mode,meta.get("outcome"),json.dumps(meta),meter_id))
    except sqlite3.Error:
        LOG.warning("AI trace metadata could not be saved")


def trace_row(row):
    data = dict(row)
    data.update(json.loads(data.pop("details")))
    if data["call_count"] is not None:
        data["model_calls"] = data["call_count"]
    return data


def percentile(values, quantile):
    return values[max(0, math.ceil(len(values)*quantile)-1)] if values else None


def dashboard(days, kind, status, session, starred, offset):
    day = str(meter.local_day()-timedelta(days=days-1))
    filters = ["t.day>=?"]
    args = [day]
    if kind:
        filters.append("t.kind=?")
        args.append(kind)
    if session:
        filters.append("t.session_tag=?")
        args.append(session)
    if starred:
        filters.append("t.starred=1")
    if status == "error":
        filters.append("t.status>=400")
    elif status == "held":
        filters.append("t.outcome IN ('needs_review','clarification')")
    elif status == "success":
        filters.append("t.status<400 AND coalesce(t.outcome,'') NOT IN ('needs_review','clarification')")
    where = " WHERE " + " AND ".join(filters)
    rows = [trace_row(row) for row in store.rows(TRACE_JOIN+where+" ORDER BY t.at DESC,t.id DESC", args)]
    # Fetch session summaries only for the selected period; no raw session ID is returned.
    sessions = store.rows("""SELECT session_tag AS id,count(*) AS requests,max(at) AS last_at,
        sum(status>=400) AS errors FROM ai_traces WHERE day>=? AND session_tag IS NOT NULL
        GROUP BY session_tag ORDER BY last_at DESC LIMIT 50""", (day,))
    duration = sorted(row["elapsed_ms"] for row in rows)
    by_day = Counter(row["day"] for row in rows)
    by_error = Counter(row["day"] for row in rows if row["status"]>=400)
    prices = [Decimal(row["cost_usd"]) for row in rows if row["cost_usd"] is not None]
    unknown_price = sum(row["cost_usd"] is None and row.get("model_calls") != 0 for row in rows)
    scores = [row["score"] for row in rows if row["score"] is not None]
    return dict(
        rows=rows[offset:offset+40], total=len(rows), sessions=sessions,
        totals=dict(errors=sum(by_error.values()),p50_ms=percentile(duration,.5),p95_ms=percentile(duration,.95),
                    model_calls=sum(row.get("model_calls") or 0 for row in rows),
                    unknown_calls=sum(row.get("model_calls") is None for row in rows),
                    known_cost_usd=str(sum(prices)),unknown_cost=unknown_price,
                    cache_hits=sum(row["mode"]=="cache" for row in rows),
                    review_count=len(scores),average_score=round(sum(scores)/len(scores),2) if scores else None),
        daily=[dict(day=date,requests=by_day[date],errors=by_error[date])
               for date in (str(meter.local_day()-timedelta(days=i)) for i in reversed(range(days)))],
        breakdown=[dict(kind=key,count=value) for key,value in Counter(row["kind"] for row in rows).most_common()],
        started_at=store.rows("SELECT min(at) AS at FROM ai_traces")[0]["at"],
    )


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    score: int = Field(ge=1,le=5)
    note: str = Field(default="",max_length=600)
    revision: int = Field(ge=1)


class Star(BaseModel):
    starred: bool


def router(permission, safe_text):
    api = APIRouter(prefix="/api/control/admin/ai")

    @api.get("/monitor")
    def monitor(days: int = Query(7,ge=1,le=90), kind: str = Query("",max_length=30),
                status: str = Query("",pattern=r"^(?:|error|held|success)$"),
                session: str = Query("",pattern=r"^(?:|S-[a-f0-9]{16})$"),
                starred: bool = False, offset: int = Query(0,ge=0),
                _=Depends(permission("usage"))):
        return dashboard(days,kind,status,session,starred,offset)

    @api.get("/traces/export")
    def export(days: int = Query(7,ge=1,le=90), _=Depends(permission("usage"))):
        first = str(meter.local_day()-timedelta(days=days-1))
        rows = store.rows(TRACE_JOIN+" WHERE t.day>=? ORDER BY t.at DESC LIMIT 10000", (first,))
        fields = ("id","at","kind","session_tag","status","elapsed_ms","mode","outcome",
                  "model","input_tokens","output_tokens","cost_usd","score")
        stream = io.StringIO()
        writer = csv.writer(stream)
        writer.writerow(fields)
        for row in rows:
            writer.writerow(["'"+v if isinstance(v,str) and v.startswith(("=","+","-","@")) else v
                             for v in (row[field] for field in fields)])
        return Response("\ufeff"+stream.getvalue(),media_type="text/csv",
                        headers={"Content-Disposition":'attachment; filename="klink-traces.csv"'})

    @api.get("/traces/{trace_id}")
    def detail(trace_id: str, _=Depends(permission("usage"))):
        rows = store.rows(TRACE_JOIN+" WHERE t.id=?", (trace_id,))
        if not rows:
            raise HTTPException(404,"추적 기록을 찾지 못했어요.")
        row = trace_row(rows[0])
        generations = store.rows("""SELECT phase,model,input_tokens,output_tokens,cached_tokens,cost_usd
             FROM generations WHERE request_id=? ORDER BY id""", (row["meter_id"],))
        review = store.rows("SELECT state,score,note,reviewer,revision,updated_at FROM ai_trace_reviews WHERE trace_id=?", (trace_id,))
        return dict(trace=row,generations=generations,review=review[0] if review else None)

    @api.patch("/traces/{trace_id}/star")
    def star(trace_id: str, payload: Star, s=Depends(permission("usage"))):
        with store.connect() as conn:
            if not conn.execute("UPDATE ai_traces SET starred=? WHERE id=?", (payload.starred,trace_id)).rowcount:
                raise HTTPException(404,"추적 기록을 찾지 못했어요.")
            store.audit(conn,s["actor"],"ai_trace_star",trace_id,{"starred":payload.starred})
        return dict(starred=payload.starred)

    @api.get("/reviews")
    def reviews(_=Depends(permission("usage"))):
        return dict(items=store.rows("""SELECT q.trace_id,q.state,q.score,q.note,q.reviewer,q.revision,
          q.updated_at,t.kind,t.status,t.outcome FROM ai_trace_reviews q JOIN ai_traces t ON t.id=q.trace_id
          ORDER BY q.state='open' DESC,q.updated_at DESC LIMIT 100"""))

    @api.post("/traces/{trace_id}/review")
    def enqueue(trace_id: str, s=Depends(permission("usage"))):
        with store.connect() as conn:
            if not conn.execute("SELECT 1 FROM ai_traces WHERE id=?", (trace_id,)).fetchone():
                raise HTTPException(404,"추적 기록을 찾지 못했어요.")
            if conn.execute("INSERT OR IGNORE INTO ai_trace_reviews(trace_id,state,updated_at) VALUES(?,'open',?)",
                            (trace_id,store.now())).rowcount:
                store.audit(conn,s["actor"],"ai_review_enqueued",trace_id)
        return dict(trace_id=trace_id)

    @api.patch("/traces/{trace_id}/review")
    def score(trace_id: str, payload: Review, s=Depends(permission("usage"))):
        note = safe_text(payload.note)
        with store.connect() as conn:
            changed = conn.execute("""UPDATE ai_trace_reviews SET state='scored',score=?,note=?,reviewer=?,
              revision=revision+1,updated_at=? WHERE trace_id=? AND revision=?""",
                (payload.score,note,s["actor"],store.now(),trace_id,payload.revision)).rowcount
            if not changed:
                raise HTTPException(409,"검토 상태가 바뀌었어요. 새로고침해 주세요.")
            store.audit(conn,s["actor"],"ai_review_scored",trace_id,{"score":payload.score})
        return dict(trace_id=trace_id,revision=payload.revision+1)

    return api
