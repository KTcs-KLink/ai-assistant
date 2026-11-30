"""Public-policy datasets, reproducible evaluation runs and prompt comparison."""
from __future__ import annotations

import json
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from time import perf_counter
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import ai_prompts, meter, store


WORKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="klink-ai-evaluation")
SourceId = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{4,79}$")]
Phrase = Annotated[str, Field(min_length=1,max_length=120)]
PromptId = Annotated[str, Field(pattern=r"^PROMPT-(?:base|[a-f0-9]{12})$")]
EvaluationMode = Literal["retrieval", "answer"]


def init():
    with store.connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS ai_datasets(
          id TEXT PRIMARY KEY, name TEXT NOT NULL, revision INTEGER NOT NULL,
          created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS ai_dataset_items(
          id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL REFERENCES ai_datasets(id),
          body TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS ai_runs(
          id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL REFERENCES ai_datasets(id),
          dataset_version INTEGER NOT NULL, name TEXT NOT NULL, mode TEXT NOT NULL,
          prompt_id TEXT NOT NULL, state TEXT NOT NULL, total INTEGER NOT NULL,
          completed INTEGER NOT NULL DEFAULT 0, started_at TEXT NOT NULL, finished_at TEXT,
          snapshot TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS ai_run_items(
          run_id TEXT NOT NULL REFERENCES ai_runs(id), position INTEGER NOT NULL,
          body TEXT NOT NULL, PRIMARY KEY(run_id,position));
        CREATE INDEX IF NOT EXISTS ai_datasets_items_lookup ON ai_dataset_items(dataset_id,created_at);
        """)
        conn.execute("UPDATE ai_runs SET state='interrupted',finished_at=? WHERE state IN ('queued','running')",(store.now(),))


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Item(Strict):
    question: str = Field(min_length=2,max_length=500)
    source_ids: list[SourceId] = Field(default_factory=list,max_length=12)
    phrases: list[Phrase] = Field(default_factory=list,max_length=8)
    expectation: Literal["", "answered", "needs_review"] = ""


class Dataset(Strict):
    name: str = Field(min_length=2,max_length=70)
    items: list[Item] = Field(default_factory=list,max_length=200)


class Run(Strict):
    dataset_id: str = Field(pattern=r"^SET-[a-f0-9]{12}$")
    name: str = Field(min_length=2,max_length=70)
    mode: EvaluationMode
    prompt_id: PromptId = ai_prompts.BASE


class Playground(Strict):
    question: str = Field(min_length=2,max_length=500)
    versions: list[PromptId] = Field(min_length=2,max_length=2)


def checked_item(item, safe_text):
    from server import hr_evidence

    question = safe_text(item.question)
    if len(question)<2 or hr_evidence.PRIVATE.search(question):
        raise HTTPException(422,"공개 규정에 대한 비식별 질문을 입력해 주세요.")
    return dict(question=question,source_ids=list(dict.fromkeys(item.source_ids)),
                phrases=list(dict.fromkeys(filter(None,map(safe_text,item.phrases)))),expectation=item.expectation)


def append(conn, dataset_id, item):
    item_id = store.uid("CASE")
    conn.execute("INSERT INTO ai_dataset_items VALUES(?,?,?,?)",
                 (item_id,dataset_id,json.dumps(item,ensure_ascii=False),store.now()))
    return item_id


def query_sources(question):
    from server import hr_evidence, hr_preflight, hr_source_verification

    if hr_preflight.decide(question):
        return []
    rows = hr_evidence.search(question, limit=5)
    return hr_source_verification.verify(question, rows) if rows else []


def answer_receipt(item, variant):
    from server import hr_answer

    request_id, blocked = meter.start_request()
    if blocked:
        return dict(status="error",validation="BUDGET_OR_MAINTENANCE"),None
    started = perf_counter()
    try:
        answer = hr_answer.generate(item["question"],prompt_variant=variant)
    except hr_answer.AnswerUnavailable as error:
        meter.finish(request_id,503,round((perf_counter()-started)*1000))
        return dict(status="error",validation=error.code),request_id
    except Exception:
        meter.finish(request_id,500,round((perf_counter()-started)*1000))
        raise
    meter.finish(request_id,200,round((perf_counter()-started)*1000),answer)
    return answer,request_id


def measure(item, mode, variant):
    start = perf_counter()
    if mode=="answer":
        answer, request_id = answer_receipt(item,variant)
        rows = answer.get("sources") or []
        paragraphs = answer.get("paragraphs") or []
    else:
        request_id = None
        rows = query_sources(item["question"])
        paragraphs = []
        answer = dict(status="found" if rows else "no_sources",
                      validation="SOURCE_VERIFIED" if rows else "NO_SOURCE")
    identifiers = list(dict.fromkeys(row["id"] for row in rows if row.get("id")))[:5]
    cited = list(dict.fromkeys(c["source_id"] for p in paragraphs for c in p.get("citations",[])))
    required = set(item["source_ids"])
    overlap = len(required.intersection(identifiers))
    text = "\n".join(p["text"] for p in paragraphs)
    normalized = re.sub(r"\s+","",unicodedata.normalize("NFKC",text)).casefold()
    missing = [phrase for phrase in item["phrases"]
               if re.sub(r"\s+","",unicodedata.normalize("NFKC",phrase)).casefold() not in normalized] if mode=="answer" else []
    score_search = mode=="retrieval" and bool(required) and answer["status"]!="error"
    metrics = dict(
        precision_at_5=overlap/5 if score_search else None,
        recall_at_5=overlap/len(required) if score_search else None,
        all_citations_present=required.issubset(cited) if required and mode=="answer" and answer["status"]!="error" else None,
        expected_status_pass=answer["status"]==item["expectation"] if item["expectation"] and mode=="answer" else None,
        phrase_coverage=(len(item["phrases"])-len(missing))/len(item["phrases"]) if item["phrases"] and mode=="answer" else None,
    )
    usage = (store.rows("""SELECT model,input_tokens,output_tokens,cached_tokens,call_count,cost_usd
                           FROM requests WHERE id=?""",(request_id,))[0] if request_id else
             dict(model=None,input_tokens=0 if mode=="retrieval" else None,output_tokens=0 if mode=="retrieval" else None,
                  cached_tokens=0 if mode=="retrieval" else None,call_count=0 if mode=="retrieval" else None,
                  cost_usd="0" if mode=="retrieval" else None))
    return dict(question=item["question"],expected_sources=item["source_ids"],found=identifiers,cited=cited,
                sources=[{k:row.get(k) for k in ("id","title","section")} for row in rows[:5]],
                answer=text,status=answer["status"],validation=answer.get("validation"),
                missing_phrases=missing,metrics=metrics,elapsed_ms=round((perf_counter()-start)*1000),
                ledger_id=request_id,usage=usage,prompt_id=variant["id"])


def run_work(run_id):
    with store.connect() as conn:
        if not conn.execute("UPDATE ai_runs SET state='running' WHERE id=? AND state='queued'",(run_id,)).rowcount:
            return
        run = dict(conn.execute("SELECT mode,snapshot FROM ai_runs WHERE id=?",(run_id,)).fetchone())
    snapshot = json.loads(run["snapshot"])
    try:
        failed = False
        for position, item in enumerate(snapshot["items"]):
            try:
                measured = measure(item,run["mode"],snapshot["prompt"])
            except Exception:
                measured = dict(question=item["question"],status="error",validation="EVALUATION_UNAVAILABLE",
                                found=[],cited=[],expected_sources=item["source_ids"],sources=[],answer="",metrics={},usage={})
            failed |= measured["status"]=="error"
            with store.connect() as conn:
                conn.execute("INSERT INTO ai_run_items VALUES(?,?,?)",
                    (run_id,position,json.dumps(measured,ensure_ascii=False)))
                conn.execute("UPDATE ai_runs SET completed=? WHERE id=?",(position+1,run_id))
        state = "partial" if failed else "completed"
    except Exception:
        state = "failed"
    with store.connect() as conn:
        conn.execute("UPDATE ai_runs SET state=?,finished_at=? WHERE id=?",(state,store.now(),run_id))


RUN_FIELDS = "id,dataset_id,dataset_version,name,mode,prompt_id,state,total,completed,started_at,finished_at"


def run_details(run_id):
    with store.connect() as conn:
        conn.execute("BEGIN")
        row = conn.execute("SELECT "+RUN_FIELDS+" FROM ai_runs WHERE id=?",(run_id,)).fetchone()
        if not row:
            raise HTTPException(404,"평가 실행 기록을 찾지 못했어요.")
        run = dict(row)
        items = [json.loads(item["body"]) for item in conn.execute(
            "SELECT body FROM ai_run_items WHERE run_id=? ORDER BY position",(run_id,))]
    if run["mode"]=="answer":
        for item in items:
            item["metrics"].pop("precision_at_5",None)
            item["metrics"].pop("recall_at_5",None)
    summary = {}
    for metric in ("precision_at_5","recall_at_5","all_citations_present","expected_status_pass","phrase_coverage"):
        values = [item["metrics"][metric] for item in items if item["metrics"].get(metric) is not None]
        summary[metric] = dict(value=round(sum(values)/len(values),4) if values else None,count=len(values))
    usage = [item["usage"] for item in items]
    known = [Decimal(row["cost_usd"]) for row in usage if row.get("cost_usd") is not None]
    summary["known_cost_usd"] = str(sum(known))
    summary["unknown_cost"] = len(items)-len(known)
    summary["errors"] = sum(item["status"]=="error" for item in items)
    return dict(run=run,items=items,summary=summary)


def router(permission, safe_text):
    api = APIRouter(prefix="/api/control/admin/ai")
    lab = permission("ai_lab")

    @api.get("/datasets")
    def datasets(_=Depends(lab)):
        rows = store.rows("""SELECT d.*,count(i.id) AS count FROM ai_datasets d
                         LEFT JOIN ai_dataset_items i ON i.dataset_id=d.id GROUP BY d.id
                         ORDER BY d.created_at DESC LIMIT 100""")
        versions = [ai_prompts.baseline(),*store.rows("""SELECT * FROM ai_prompt_versions
                       WHERE base_version=? ORDER BY created_at DESC LIMIT 100""",(ai_prompts.baseline()["base_version"],))]
        return dict(items=rows,versions=versions,runs=store.rows(
            "SELECT "+RUN_FIELDS+" FROM ai_runs ORDER BY started_at DESC LIMIT 100"))

    @api.post("/datasets",status_code=201)
    def create(payload: Dataset, s=Depends(lab)):
        name = safe_text(payload.name)
        if len(name)<2:
            raise HTTPException(422,"평가셋 이름을 입력해 주세요.")
        items = [checked_item(item,safe_text) for item in payload.items]
        dataset_id = store.uid("SET")
        with store.connect() as conn:
            conn.execute("INSERT INTO ai_datasets VALUES(?,?,1,?)",(dataset_id,name,store.now()))
            for item in items:
                append(conn,dataset_id,item)
            store.audit(conn,s["actor"],"ai_dataset_created",dataset_id,{"items":len(items)})
        return dict(id=dataset_id)

    @api.get("/datasets/{dataset_id}")
    def dataset(dataset_id: str, _=Depends(lab)):
        rows = store.rows("SELECT * FROM ai_datasets WHERE id=?",(dataset_id,))
        if not rows:
            raise HTTPException(404,"평가셋을 찾지 못했어요.")
        items = store.rows("SELECT id,body FROM ai_dataset_items WHERE dataset_id=? ORDER BY created_at,id",(dataset_id,))
        return dict(dataset=rows[0],items=[dict(id=row["id"],**json.loads(row["body"])) for row in items])

    @api.post("/datasets/{dataset_id}/items", status_code=201)
    def add(dataset_id: str, payload: Item, s=Depends(lab)):
        item = checked_item(payload,safe_text)
        with store.connect() as conn:
            if not conn.execute("UPDATE ai_datasets SET revision=revision+1 WHERE id=?",(dataset_id,)).rowcount:
                raise HTTPException(404,"평가셋을 찾지 못했어요.")
            item_id = append(conn,dataset_id,item)
            store.audit(conn,s["actor"],"ai_dataset_item_added",dataset_id,{"item_id":item_id})
        return dict(id=item_id)

    @api.post("/runs",status_code=202)
    def run(payload: Run, s=Depends(lab)):
        if payload.mode=="answer" and s["role"]!="owner":
            raise HTTPException(403,"모델을 사용하는 평가는 운영 책임자 권한이 필요해요.")
        variant = ai_prompts.variant(payload.prompt_id)
        run_id = store.uid("RUN")
        name = safe_text(payload.name)
        with store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            dataset = conn.execute("SELECT revision FROM ai_datasets WHERE id=?",(payload.dataset_id,)).fetchone()
            items = [json.loads(row["body"]) for row in conn.execute(
                "SELECT body FROM ai_dataset_items WHERE dataset_id=? ORDER BY created_at,id",(payload.dataset_id,))]
            if not dataset or not items:
                raise HTTPException(422,"질문이 있는 평가셋을 선택해 주세요.")
            if conn.execute("SELECT 1 FROM ai_runs WHERE state IN ('queued','running')").fetchone():
                raise HTTPException(409,"실행 중인 평가가 끝난 뒤 다시 시도해 주세요.")
            snapshot = json.dumps(dict(items=items,prompt=variant),ensure_ascii=False)
            conn.execute("""INSERT INTO ai_runs(id,dataset_id,dataset_version,name,mode,prompt_id,state,total,started_at,snapshot)
              VALUES(?,?,?,?,?,?,'queued',?,?,?)""",
                (run_id,payload.dataset_id,dataset["revision"],name,payload.mode,variant["id"],len(items),store.now(),snapshot))
            store.audit(conn,s["actor"],"ai_evaluation_started",run_id,{"mode":payload.mode,"items":len(items),"prompt":variant["id"]})
        WORKER.submit(run_work,run_id)
        return dict(id=run_id,state="queued")

    @api.get("/runs/{run_id}")
    def get_run(run_id: str, _=Depends(lab)):
        return run_details(run_id)

    @api.post("/playground")
    def playground(payload: Playground, s=Depends(permission("settings"))):
        item = checked_item(Item(question=payload.question),safe_text)
        variants = [ai_prompts.variant(version_id) for version_id in payload.versions]
        output = [measure(item,"answer",variant) for variant in variants]
        with store.connect() as conn:
            store.audit(conn,s["actor"],"ai_playground_compared",detail={"prompt_ids":payload.versions})
        return dict(items=output)

    return api
