"""Loopback-only mock workflow API. Every actor is synthetic, never real HR authorization."""
from __future__ import annotations

import hashlib
import re
import secrets
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator

from server.hr_work_catalog import library_templates
from server import hr_data_policy
from . import local_employee

from . import business_store as store
from .business_catalog import ACTORS, DATA, REVISION, TEMPLATES, catalog_entry, source

PREFIX="/api/control/business"
COOKIE="klink_business_demo"
SESSIONS={}
ACTOR=Literal["writer","colleague","lead","hr","observer"]


def known_template(value):
    if value not in TEMPLATES:raise ValueError('지원하는 서식을 선택해 주세요.')
    return value


TemplateId=Annotated[str,AfterValidator(known_template)]


def local_boundary(request:Request):
    import os
    if request.client and request.client.host not in {"127.0.0.1","::1","testclient"}:raise HTTPException(403,"로컬 시연에서만 이용할 수 있습니다.")
    if (not getattr(request.state,"share_access",False) and
        request.headers.get("host","").split(":")[0] not in {"127.0.0.1","localhost","testserver"}):raise HTTPException(403,"허용된 로컬 주소가 아닙니다.")
    allowed={"http://127.0.0.1:8890","http://localhost:8890","http://testserver"}|{value for value in os.getenv("KLINK_UNIFIED_ORIGINS","").split(",") if value}
    if request.method not in {"GET","HEAD","OPTIONS"} and request.headers.get("origin") not in allowed:raise HTTPException(403,"같은 화면에서 요청해 주세요.")


router=APIRouter(prefix=PREFIX,dependencies=[Depends(local_boundary)])


def actor(request:Request):
    token=hashlib.sha256(request.cookies.get(COOKIE,"").encode()).hexdigest()
    session=SESSIONS.get(token)
    if not hr_data_policy.reference_only():
        roles = local_employee.business_roles(local_employee.account(request))
        if not roles:
            raise HTTPException(403,"전자결재 역할이 연결되지 않았습니다.")
        if not session or session['expires']<time.time() or session.get('login')!=request.state.employee_login or session['actor'] not in roles:
            return roles[0]
    if not session or session["expires"]<time.time():raise HTTPException(401,"시연 역할을 선택해 주세요.")
    return session["actor"]


class Strict(BaseModel):model_config=ConfigDict(extra="forbid")
class DemoSession(Strict):actor_id:ACTOR="writer"
class Fields(Strict):
    title:str=Field(min_length=1,max_length=120)
    fields:dict[str,str]=Field(max_length=40)
    reviewers:list[ACTOR]=Field(default_factory=list,max_length=2)
    references:list[ACTOR]=Field(default_factory=list,max_length=5)
    visibility:Literal["participants","department"]="participants"
    @field_validator("title")
    @classmethod
    def valid_title(cls,value):
        if not value.strip() or any(ord(c)<32 for c in value):raise ValueError("invalid title")
        return value.strip()
class NewDocument(Fields):
    template_id:TemplateId
    kind:Literal["approval","report"]="approval"
    folder_id:str|None=None
    occurrence:str|None=None
class UpdateDocument(Fields):revision:int=Field(ge=1)
class Action(Strict):
    revision:int=Field(ge=1)
    action:Literal["submit","publish","withdraw","approve","return"]
    note:str=Field(default="",max_length=500)
    confirmed:Literal[True]
class Folder(Strict):
    title:str=Field(min_length=1,max_length=80)
    description:str=Field(default="",max_length=500)
    template_id:TemplateId="weekly"
    privacy:Literal["department","reporters","self"]="self"
    reporters:list[ACTOR]=Field(min_length=1,max_length=5)
    references:list[ACTOR]=Field(default_factory=list,max_length=5)
    frequency:Literal["daily","weekly","monthly","ad_hoc"]="weekly"
    start_date:str
    @field_validator("start_date")
    @classmethod
    def valid_date(cls,value):
        from datetime import date
        return date.fromisoformat(value).isoformat()
    @field_validator("title")
    @classmethod
    def valid_title(cls,value):
        if not value.strip() or any(ord(c)<32 for c in value):raise ValueError("invalid title")
        return value.strip()
    @field_validator("reporters","references")
    @classmethod
    def unique(cls,value):
        if len(set(value))!=len(value):raise ValueError("duplicate actors")
        return value
class FolderChange(Strict):
    revision:int=Field(ge=1)
    paused:bool
    privacy:Literal["department","reporters","self"]
class Generate(Strict):
    revision:int=Field(ge=1)
    through:str


@router.get("/catalog")
def catalog(request:Request):
    return dict(revision=REVISION,templates=[catalog_entry(key) for key in TEMPLATES],
                chat_templates=library_templates(),
                actors=list(ACTORS.values()),switchable_actors=list(ACTORS) if hr_data_policy.reference_only() else local_employee.business_roles(local_employee.account(request)),
                mode="LOCAL_MOCK",database_ingestion="HOLD",external_database_writes=0,official_submission=False)


@router.post("/demo-session")
def demo_session(data:DemoSession,request:Request,response:Response):
    if not hr_data_policy.reference_only() and data.actor_id not in local_employee.business_roles(local_employee.account(request)):
        raise HTTPException(403,"현재 시연 계정에 지정된 역할을 선택해 주세요.")
    for key,item in list(SESSIONS.items()):
        if item["expires"]<time.time():SESSIONS.pop(key,None)
    if len(SESSIONS)>200:raise HTTPException(429,"시연 접속 수 한도에 도달했습니다.")
    token=secrets.token_urlsafe(32);SESSIONS[hashlib.sha256(token.encode()).hexdigest()]=dict(actor=data.actor_id,expires=time.time()+28800,login=getattr(request.state,'employee_login',None))
    response.set_cookie(COOKIE,token,httponly=True,samesite="strict",path=PREFIX,max_age=28800,
                        secure=getattr(request.state,"share_access",False))
    return dict(actor=ACTORS[data.actor_id],mode="LOCAL_MOCK",production_authorized=False)


@router.get("/session")
def session(who=Depends(actor)):return dict(actor=ACTORS[who],mode="LOCAL_MOCK",production_authorized=False)
@router.get("/workspace")
def workspace(who=Depends(actor)):return dict(**store.snapshot(who),database_ingestion="HOLD",synthetic=True)
@router.post("/folders",status_code=201)
def new_folder(data:Folder,who=Depends(actor)):return store.create_folder(who,data.model_dump())
@router.patch("/folders/{key}")
def edit_folder(key:str,data:FolderChange,who=Depends(actor)):return store.change_folder(who,key,data.revision,data.model_dump(exclude={"revision"}))
@router.post("/folders/{key}/generate")
def generate(key:str,data:Generate,who=Depends(actor)):
    from datetime import date
    try:date.fromisoformat(data.through)
    except ValueError:raise HTTPException(422,"회차 기준일을 확인해 주세요.") from None
    return store.generate(who,key,data.revision,data.through)
@router.post("/documents",status_code=201)
def new_document(data:NewDocument,who=Depends(actor)):return store.create_document(who,data.model_dump())
@router.get("/documents/{key}")
def get_document(key:str,who=Depends(actor)):return store.get_document(who,key)
@router.put("/documents/{key}")
def save_document(key:str,data:UpdateDocument,who=Depends(actor)):
    return store.update_document(who,key,data.revision,data.model_dump(exclude={"revision"}))
@router.post("/documents/{key}/actions")
def act(key:str,data:Action,who=Depends(actor)):return store.transition(who,key,data.revision,data.action,data.note)
@router.get("/templates/{key}/original/{extension}")
def original(key:str,extension:Literal["pdf","hwp","hwpx"]):
    from server.hr_work_api import download_public_form
    from .business_catalog import PUBLIC_LIBRARY_PDFS

    from server.hr_public_forms import CATALOG
    retained = CATALOG['library'].get(key, {}).get('original')
    if retained and CATALOG['files'][retained]['filename'].endswith('.' + extension):
        return download_public_form(retained)
    if extension == 'pdf' and key in PUBLIC_LIBRARY_PDFS:
        return download_public_form(PUBLIC_LIBRARY_PDFS[key])
    item=source(key)
    if extension not in item["files"]:raise HTTPException(404,"이 형식의 공개 원본 파일을 확인하지 못했어요.")
    return FileResponse(DATA/item["files"][extension]["path"],filename=key+"-public-original."+extension)
@router.get('/templates/{key}/blank/pdf')
def blank(key:str):
    return original(key,'pdf')
@router.get("/documents/{key}/pdf")
def pdf(key:str,download:bool=False,who=Depends(actor)):
    from .business_pdf import render
    doc=store.get_document(who,key);data=render(doc)
    return Response(data,media_type="application/pdf",headers={"Content-Disposition":("attachment" if download else "inline")+f'; filename="klink-{key}.pdf"',"Cache-Control":"no-store"})
@router.get("/documents/{key}/hwp")
def weekly_hwp(key: str, who=Depends(actor)):
    from server.hr_original_report import weekly_report
    document = store.get_document(who, key)
    if document['template_id'] == 'condolence':
        from server.hr_native_forms import native_hwp
        data = native_hwp('condolence',document['fields'])
        return Response(data,media_type='application/x-hwp',headers={'Content-Disposition':'attachment; filename="condolence-filled.hwp"', 'Cache-Control':'no-store'})
    if document['template_id'] != 'weekly':
        raise HTTPException(404, '이 업무에 연결된 주간 보고서 원본이 없습니다.')
    data = weekly_report(document['fields'])
    return Response(data, media_type='application/x-hwp', headers={
        'Content-Disposition': 'attachment; filename="weekly-report-filled.hwp"', 'Cache-Control': 'no-store'})

@router.post("/documents/{key}/attachments")
async def upload(key:str,revision:int=Form(...),file:UploadFile=File(...),who=Depends(actor)):
    content=await file.read(5*1024*1024+1)
    if not content or len(content)>5*1024*1024:raise HTTPException(413,"첨부파일은 0바이트 초과, 5MB 이하로 올려 주세요.")
    filename=re.split(r"[/\\]",file.filename or "attachment")[-1]
    if len(filename)>120 or any(ord(c)<32 for c in filename):raise HTTPException(422,"첨부파일 이름을 확인해 주세요.")
    extension=filename.rsplit(".",1)[-1].lower()
    if extension=="pdf":
        from .pdf_runtime import read_pdf
        try:
            read_pdf(content,max_pages=50)
        except Exception:raise HTTPException(422,"암호 없는 50쪽 이하의 PDF만 지원합니다.") from None
    elif extension=="txt":
        try:content.decode("utf-8")
        except UnicodeDecodeError:raise HTTPException(422,"텍스트는 UTF-8 파일로 올려 주세요.") from None
    else:raise HTTPException(422,"PDF와 TXT 첨부만 지원합니다.")
    return store.attach(who,key,revision,filename,content,extension)
@router.get("/documents/{key}/attachments/{attachment_id}")
def download_attachment(key:str,attachment_id:str,who=Depends(actor)):
    path,item=store.attachment(who,key,attachment_id)
    return FileResponse(path,filename=item["name"],media_type="application/pdf" if item["extension"]=="pdf" else "text/plain; charset=utf-8")
