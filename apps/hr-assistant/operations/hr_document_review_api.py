"""Session-owned, revision-bound local precheck and correction workflow."""
from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from . import hr_document_review as review, store, automation


def init():
    with store.connect() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS document_reviews(
          id TEXT PRIMARY KEY,owner TEXT NOT NULL,title TEXT NOT NULL,scope TEXT NOT NULL,
          state TEXT NOT NULL,version INTEGER NOT NULL,revision INTEGER NOT NULL,
          created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS idx_document_reviews_owner ON document_reviews(owner,updated_at);
        CREATE TABLE IF NOT EXISTS document_review_versions(
          review_id TEXT NOT NULL REFERENCES document_reviews(id),version INTEGER NOT NULL,
          filename TEXT NOT NULL,file_sha256 TEXT NOT NULL,file_bytes BLOB NOT NULL,
          extracted_text TEXT NOT NULL,result TEXT NOT NULL,created_at TEXT NOT NULL,
          PRIMARY KEY(review_id,version));
        CREATE TABLE IF NOT EXISTS document_review_events(
          id INTEGER PRIMARY KEY,review_id TEXT NOT NULL REFERENCES document_reviews(id),
          version INTEGER NOT NULL,revision INTEGER NOT NULL,kind TEXT NOT NULL,
          actor TEXT NOT NULL,note TEXT NOT NULL,checks TEXT NOT NULL,created_at TEXT NOT NULL);
        ''')


class Decision(BaseModel):
    model_config=ConfigDict(extra='forbid')
    revision:int=Field(ge=1)
    note:str=Field(default='',max_length=1500)
    checks:list[str]=Field(default_factory=list,max_length=12)
    original_checked:bool=False


def event(c,row,kind,actor,note='',checks=()):
    c.execute('INSERT INTO document_review_events(review_id,version,revision,kind,actor,note,checks,created_at) VALUES(?,?,?,?,?,?,?,?)',
              (row['id'],row['version'],row['revision'],kind,actor,note,json.dumps(checks,ensure_ascii=False),store.now()))
    store.audit(c,actor,'document_review_'+kind,row['id'],dict(version=row['version'],revision=row['revision']))


def item(c,id,owner=None):
    row=c.execute('SELECT * FROM document_reviews WHERE id=?'+(' AND owner=?'if owner else''),(id,owner)if owner else(id,)).fetchone()
    if not row:
        raise HTTPException(404,'본인의 검토 문서를 찾을 수 없습니다.')
    return dict(row)


def current(c,row):
    return c.execute('SELECT * FROM document_review_versions WHERE review_id=? AND version=?',(row['id'],row['version'])).fetchone()


def registered_by_reviewer(c,id):
    return bool(c.execute("SELECT 1 FROM document_review_events WHERE review_id=? AND kind='reviewer_created'",(id,)).fetchone())


def detail(c,row):
    v=current(c,row)
    return dict(**row,filename=v['filename'],file_sha256=v['file_sha256'],result=json.loads(v['result']),
        versions=[dict(x)for x in c.execute('SELECT version,filename,file_sha256,created_at FROM document_review_versions WHERE review_id=? ORDER BY version DESC',(row['id'],))],
        events=[dict(dict(x),checks=json.loads(x['checks']))for x in c.execute('SELECT version,revision,kind,actor,note,checks,created_at FROM document_review_events WHERE review_id=? ORDER BY id',(row['id'],))],
        company='KEPCO',actual_hr_submission=False,external_messages_sent=False)


def check_revision(row,revision):
    if row['revision']!=revision:
        raise HTTPException(409,'다른 변경이 먼저 저장되었습니다. 새로고침 후 다시 확인해 주세요.')


def prepared(file,scope):
    try:
        data=file.file.read(review.MAX_FILE+1)
        extracted=review.extract(file.filename or '',data)
        result=review.analyze(extracted,scope)
        return data,extracted,result
    except review.ReviewInputError as exc:
        raise HTTPException(422,str(exc)) from None
    except Exception:
        raise HTTPException(503,'검토 기준을 확인하지 못했습니다. 원문 연결 상태를 확인한 뒤 다시 시도해 주세요.') from None
    finally:
        file.file.close()


def write_version(c,row,data,extracted,result):
    c.execute('INSERT INTO document_review_versions VALUES(?,?,?,?,?,?,?,?)',
        (row['id'],row['version'],extracted['filename'],extracted['sha256'],data,extracted['text'],json.dumps(result,ensure_ascii=False),store.now()))


def create_router(session_for,permission,safe_text):
    router=APIRouter()
    base='/api/control/document-reviews'
    admin='/api/control/admin/document-reviews'
    reviewer=permission('cases')

    def policy():
        try:return review.policy()
        except Exception:raise HTTPException(503,'검토 기준 원문을 확인할 수 없습니다.') from None

    @router.get(base+'/policy')
    def employee_policy(request:Request):
        session_for(request)
        return policy()

    @router.get(admin+'/policy')
    def reviewer_policy(s=Depends(reviewer)):
        return policy()

    @router.get(base)
    def listing(request:Request):
        s=session_for(request)
        with store.connect()as c:
            rows=c.execute('SELECT * FROM document_reviews WHERE owner=? ORDER BY updated_at DESC',(s['id'],)).fetchall()
        return dict(items=[dict(x)for x in rows],actual_hr_submission=False)

    def register(s,file,title,scope,*,reviewer_upload=False):
        title=safe_text(title)
        if len(title)<2:raise HTTPException(422,'검토 제목을 두 글자 이상 적어 주세요.')
        data,extracted,result=prepared(file,scope)
        with store.connect()as c:
            c.execute('BEGIN IMMEDIATE')
            if c.execute('SELECT count(*)FROM document_reviews WHERE owner=?',(s['id'],)).fetchone()[0]>=30:
                raise HTTPException(429,'체험 문서 30개 한도에 도달했습니다.')
            row=dict(id=store.uid('DOC'),owner=s['id'],title=title,scope=scope,
                     state='submitted' if reviewer_upload else 'draft',version=1,revision=1,
                     created_at=store.now(),updated_at=store.now())
            c.execute('INSERT INTO document_reviews VALUES(:id,:owner,:title,:scope,:state,:version,:revision,:created_at,:updated_at)',row)
            write_version(c,row,data,extracted,result)
            event(c,row,'reviewer_created' if reviewer_upload else 'created',s['actor'])
            return detail(c,row)

    @router.post(base,status_code=201)
    def upload(request:Request,file:UploadFile=File(),title:str=Form(min_length=2,max_length=100),scope:Literal['non_regular','part_time','unknown']=Form()):
        return register(session_for(request),file,title,scope)

    @router.post(admin,status_code=201)
    def reviewer_register(file:UploadFile=File(),title:str=Form(min_length=2,max_length=100),
                          scope:Literal['non_regular','part_time','unknown']=Form(),s=Depends(reviewer)):
        return register(s,file,title,scope,reviewer_upload=True)

    @router.get(base+'/{id}')
    def own(id:str,request:Request):
        s=session_for(request)
        with store.connect()as c:return detail(c,item(c,id,s['id']))

    @router.post(base+'/{id}/resubmit')
    def resubmit(id:str,request:Request,revision:int=Form(ge=1),file:UploadFile=File()):
        return replace_document(id,revision,file,session_for(request))

    @router.post(admin+'/{id}/resubmit')
    def reviewer_resubmit(id:str,revision:int=Form(ge=1),file:UploadFile=File(),s=Depends(reviewer)):
        return replace_document(id,revision,file,s,reviewer_upload=True)

    def replace_document(id,revision,file,s,*,reviewer_upload=False):
        owner=None if reviewer_upload else s['id']
        with store.connect()as c:
            row=item(c,id,owner);check_revision(row,revision)
            if reviewer_upload and not registered_by_reviewer(c,id):
                raise HTTPException(403,'직원이 제출한 문서는 직원이 수정본을 등록해 주세요.')
            if row['state']=='cancelled':raise HTTPException(409,'취소된 검토에는 수정본을 등록할 수 없습니다.')
            if row['version']>=10:raise HTTPException(429,'문서별 수정본은 10개까지 보관합니다.')
        data,extracted,result=prepared(file,row['scope'])
        with store.connect()as c:
            c.execute('BEGIN IMMEDIATE');row=item(c,id,owner);check_revision(row,revision)
            if row['state']=='cancelled':raise HTTPException(409,'취소된 검토입니다.')
            if current(c,row)['file_sha256']==extracted['sha256']:
                raise HTTPException(409,'현재 문서와 같은 파일입니다. 수정한 파일을 선택해 주세요.')
            row.update(version=row['version']+1,revision=row['revision']+1,
                       state='submitted' if reviewer_upload else 'resubmitted',updated_at=store.now())
            c.execute('UPDATE document_reviews SET version=:version,revision=:revision,state=:state,updated_at=:updated_at WHERE id=:id',row)
            write_version(c,row,data,extracted,result);event(c,row,'resubmitted',s['actor'],'수정본 등록으로 이전 버전의 검토·보완 요청 판정을 새 버전에 적용하지 않습니다.')
            return detail(c,row)

    @router.post(base+'/{id}/submit')
    def submit(id:str,payload:Decision,request:Request):
        s=session_for(request)
        with store.connect()as c:
            c.execute('BEGIN IMMEDIATE');row=item(c,id,s['id']);check_revision(row,payload.revision)
            if row['state']not in {'draft','resubmitted'}:raise HTTPException(409,'현재 상태에서는 검토 요청을 보낼 수 없습니다.')
            row.update(revision=row['revision']+1,state='submitted',updated_at=store.now())
            c.execute('UPDATE document_reviews SET revision=:revision,state=:state,updated_at=:updated_at WHERE id=:id',row)
            event(c,row,'submitted',s['actor'])
            return detail(c,row)

    @router.post(base+'/{id}/cancel')
    def cancel(id:str,payload:Decision,request:Request):
        s=session_for(request)
        with store.connect()as c:
            c.execute('BEGIN IMMEDIATE');row=item(c,id,s['id']);check_revision(row,payload.revision)
            if row['state']=='cancelled':raise HTTPException(409,'이미 취소한 검토입니다.')
            row.update(revision=row['revision']+1,state='cancelled',updated_at=store.now())
            c.execute('UPDATE document_reviews SET revision=:revision,state=:state,updated_at=:updated_at WHERE id=:id',row)
            event(c,row,'cancelled',s['actor']);return detail(c,row)

    @router.get(admin)
    def admin_list(s=Depends(reviewer)):
        with store.connect()as c:
            rows=c.execute("SELECT * FROM document_reviews WHERE state IN ('submitted','needs_info','completed','resubmitted')ORDER BY updated_at DESC").fetchall()
        return dict(items=[dict(x)for x in rows],actual_hr_submission=False)

    @router.get(admin+'/{id}')
    def admin_detail(id:str,s=Depends(reviewer)):
        with store.connect()as c:return detail(c,item(c,id))

    @router.get(base+'/{id}/file')
    def own_file(id:str,request:Request,version:int|None=None):
        s=session_for(request)
        return file_response(id,s['id'],version)

    @router.get(admin+'/{id}/file')
    def admin_file(id:str,version:int|None=None,s=Depends(reviewer)):
        return file_response(id,None,version)

    def file_response(id,owner,version):
        from urllib.parse import quote
        with store.connect()as c:
            row=item(c,id,owner)
            v=c.execute('SELECT filename,file_bytes FROM document_review_versions WHERE review_id=? AND version=?',(id,version or row['version'])).fetchone()
            if not v:raise HTTPException(404,'해당 버전을 찾을 수 없습니다.')
            return Response(v['file_bytes'],media_type='application/octet-stream',headers={
                'Content-Disposition':"attachment; filename*=UTF-8''"+quote(v['filename']),
                'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})

    @router.post(admin+'/{id}/request-correction')
    def correction(id:str,payload:Decision,s=Depends(reviewer)):
        note=safe_text(payload.note)
        if len(note)<5:raise HTTPException(422,'보완 요청 내용을 다섯 글자 이상 적어 주세요.')
        with store.connect()as c:
            c.execute('BEGIN IMMEDIATE');row=item(c,id);check_revision(row,payload.revision)
            if row['state']!='submitted':raise HTTPException(409,'담당자 검토 요청 상태에서만 보완을 요청할 수 있습니다.')
            result=json.loads(current(c,row)['result'])
            allowed={x['id']for x in result['checks']if x['status']!='not_applicable'}
            if len(set(payload.checks))!=len(payload.checks) or not set(payload.checks)<=allowed:
                raise HTTPException(422,'문서 검토 항목을 다시 확인해 주세요.')
            row.update(revision=row['revision']+1,state='needs_info',updated_at=store.now())
            c.execute('UPDATE document_reviews SET revision=:revision,state=:state,updated_at=:updated_at WHERE id=:id',row)
            event(c,row,'correction_requested',s['actor'],note,payload.checks)
            if not registered_by_reviewer(c,id):
                automation.notify(c,row['owner'],f'doc:{id}:{row["revision"]}','서류 보완 요청',row['title'],'/hr/document-review')
            return detail(c,row)

    @router.post(admin+'/{id}/complete')
    def complete(id:str,payload:Decision,s=Depends(reviewer)):
        note=safe_text(payload.note)
        if not payload.original_checked or len(note)<5:
            raise HTTPException(422,'원본·적용 조건을 확인하고 검토 기록을 남겨 주세요.')
        try:reg=review.policy()
        except Exception:raise HTTPException(503,'현재 검토 기준 원문을 확인할 수 없습니다.') from None
        with store.connect()as c:
            c.execute('BEGIN IMMEDIATE');row=item(c,id);check_revision(row,payload.revision)
            if row['state']!='submitted':raise HTTPException(409,'검토 요청 상태에서만 사전검토를 마칠 수 있습니다.')
            result=json.loads(current(c,row)['result'])
            if result['policy_sha256']!=reg['sha256'] or result['status']!='ready_for_reviewer':
                raise HTTPException(409,'기재내용·적용 대상·원문 버전을 먼저 확인해 주세요. 보완 요청 또는 수정본 재검토가 필요합니다.')
            row.update(revision=row['revision']+1,state='completed',updated_at=store.now())
            c.execute('UPDATE document_reviews SET revision=:revision,state=:state,updated_at=:updated_at WHERE id=:id',row)
            event(c,row,'completed',s['actor'],note)
            if not registered_by_reviewer(c,id):
                automation.notify(c,row['owner'],f'doc:{id}:{row["revision"]}','사전검토 결과 안내',row['title'],'/hr/document-review')
            return detail(c,row)

    return router
