"""Local JSON simulation store. No database client, ingestion, or outbound calls."""
from __future__ import annotations

import calendar
import copy
import json
import os
import threading
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from server import hr_public_forms
from server.hr_data_policy import LOCAL_HR_STAFF_ACCOUNT, single_login_account

from .business_catalog import ACCOUNT_ROLES, ACTORS, REVISION, can_fill_original, source, template, validate_fields

LOCK = threading.RLock()
ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.getenv("KLINK_BUSINESS_DATA", str(ROOT/".demo-logs/business-module")))


def now(): return datetime.now(ZoneInfo("Asia/Seoul")).isoformat(timespec="seconds")
def uid(): return uuid.uuid4().hex
def read():
    path = DATA/"state.json"
    if not path.exists(): return dict(schema=1, folders=[], documents=[])
    try:
        if path.stat().st_size>20*1024*1024: raise ValueError()
        state=json.loads(path.read_text(encoding="utf-8"))
        if state.get("schema") != 1: raise ValueError()
        return state
    except (ValueError, OSError): raise HTTPException(503, "로컬 저장 기록을 확인하지 못했습니다. 원본 파일을 보존하고 재확인해 주세요.") from None


def write(state):
    DATA.mkdir(parents=True, exist_ok=True)
    path=DATA/("state-"+uid()+".tmp")
    try:
        with path.open("w",encoding="utf-8") as stream:
            json.dump(state,stream,ensure_ascii=False,indent=2);stream.flush();os.fsync(stream.fileno())
        path.replace(DATA/"state.json")
    finally:
        if path.exists():path.unlink()


def find(rows, key):
    item=next((row for row in rows if row["id"]==key),None)
    if not item: raise HTTPException(404, "문서를 찾을 수 없거나 열람 권한이 없습니다.")
    return item


def revision(item, expected):
    if item["revision"] != expected: raise HTTPException(409,"다른 화면에서 변경되었습니다. 다시 조회한 뒤 처리해 주세요.")


def event(item, actor, action, note=""):
    item["revision"]+=1;item["updated_at"]=now()
    item.setdefault("events",[]).append(dict(at=now(),actor=actor,action=action,note=note))


def in_actor_workspace(record, actor):
    # A role shared across demo modes must not inherit another login's private drafts.
    original_roles = ACCOUNT_ROLES[LOCAL_HR_STAFF_ACCOUNT]
    if actor in original_roles:
        return True
    account = single_login_account()
    if record.get("demo_account"):
        return record["demo_account"] == account
    return account is None or record.get("owner", record.get("operator")) in original_roles


def folder_readable(folder, actor):
    if not in_actor_workspace(folder, actor):
        return False
    return (actor==folder["operator"] or actor in folder["reporters"] or actor in folder["references"] or
            folder["privacy"]=="department" and ACTORS[actor]["department"]==folder["department"])


def accessible_folder(state, key, actor):
    folder = find(state["folders"], key)
    if not in_actor_workspace(folder, actor):
        raise HTTPException(404, "보고서함을 찾을 수 없거나 열람 권한이 없습니다.")
    return folder


def visible(doc, actor, state):
    if not in_actor_workspace(doc, actor):
        return False
    if doc["owner"]==actor:return True
    if doc["status"]=="draft":return False
    if doc["kind"]=="approval":
        return actor in doc["reviewers"] or actor in doc["references"] or doc["visibility"]=="department" and ACTORS[actor]["department"]==doc["department"]
    folder=find(state["folders"],doc["folder_id"])
    if actor==folder["operator"] or actor in folder["references"]:return True
    if folder["privacy"]=="self":return False
    return folder_readable(folder,actor)


def detail(doc, actor, state):
    if not visible(doc,actor,state):raise HTTPException(404,"문서를 찾을 수 없거나 열람 권한이 없습니다.")
    result=copy.deepcopy(doc)
    if doc.get('public_form_revision') == hr_public_forms.REVISION:
        result['public_form'] = hr_public_forms.public_form('library', doc['template_id'])
    result["can_edit"]=doc["owner"]==actor and doc["status"] in {"draft","returned","withdrawn"}
    result["can_approve"]=(doc["status"]=="pending" and doc["reviewers"][doc["step"]]==actor)
    result["can_withdraw"]=doc["owner"]==actor and doc["status"]=="pending"
    return result


def snapshot(actor):
    with LOCK:
        state=read()
        docs=[detail(row,actor,state) for row in state["documents"] if visible(row,actor,state)]
        folders=[]
        for row in state["folders"]:
            if not folder_readable(row,actor):continue
            item=copy.deepcopy(row);item["can_manage"]=actor==row["operator"];item["can_write"]=actor in row["reporters"] and not row["paused"]
            # Self-private viewers receive only their own completion status, never peers' identities/counts.
            item["completion"]={day: [d["owner"] for d in state["documents"] if d.get("folder_id")==row["id"] and d.get("occurrence")==day and d["status"]=="published" and visible(d,actor,state)] for day in row["occurrences"]}
            if row["privacy"]=="self" and actor!=row["operator"] and actor not in row["references"]:
                item["reporters"]=[actor] if actor in row["reporters"] else []
            folders.append(item)
        return dict(documents=sorted(docs,key=lambda x:x["updated_at"],reverse=True),folders=folders)


def create_folder(actor, data):
    template(data["template_id"])
    if not data["reporters"]:raise HTTPException(422,"보고자를 한 명 이상 지정해 주세요.")
    with LOCK:
        state=read()
        if len(state["folders"])>=100:raise HTTPException(409,"시연 보고서함은 100개까지 만들 수 있습니다.")
        folder=dict(id=uid(),operator=actor,department=ACTORS[actor]["department"],revision=1,
                    paused=False,created_at=now(),updated_at=now(),occurrences=[],events=[],**data)
        if account := single_login_account():
            folder["demo_account"] = account
        state["folders"].append(folder);write(state);return folder


def change_folder(actor, key, expected, changes):
    with LOCK:
        state=read();folder=accessible_folder(state,key,actor)
        if folder["operator"]!=actor:raise HTTPException(403,"보고서 운영자만 설정할 수 있습니다.")
        revision(folder,expected)
        folder.update(changes);event(folder,actor,"folder_settings_changed");write(state);return folder


def generate(actor,key,expected,through):
    with LOCK:
        state=read();folder=accessible_folder(state,key,actor)
        if actor!=folder["operator"]:raise HTTPException(403,"보고서 운영자만 회차를 생성할 수 있습니다.")
        revision(folder,expected)
        if folder["paused"]:raise HTTPException(409,"중지한 보고서입니다.")
        start=date.fromisoformat(folder["start_date"]);finish=date.fromisoformat(through)
        if finish<start or (finish-start).days>366:raise HTTPException(422,"시작일부터 1년 이내의 회차만 생성할 수 있습니다.")
        if finish>datetime.now(ZoneInfo("Asia/Seoul")).date():raise HTTPException(422,"미래 회차는 생성할 수 없습니다.")
        dates=[];cursor=start
        if folder["frequency"]=="ad_hoc":dates=[finish.isoformat()]
        else:
            while cursor<=finish:
                dates.append(cursor.isoformat())
                if folder["frequency"]=="daily":cursor+=timedelta(days=1)
                elif folder["frequency"]=="weekly":cursor+=timedelta(days=7)
                else:
                    month=cursor.month%12+1;year=cursor.year+(cursor.month//12)
                    cursor=date(year,month,min(start.day,calendar.monthrange(year,month)[1]))
        folder["occurrences"]=sorted(set(folder["occurrences"]+dates))
        event(folder,actor,"occurrences_generated",through);write(state);return folder


def check_people(reviewers,references,actor):
    if any(x not in ACTORS for x in reviewers+references):raise HTTPException(422,"허용된 시연 계정을 지정해 주세요.")
    if len(set(reviewers))!=len(reviewers) or len(set(references))!=len(references):raise HTTPException(422,"같은 사람을 중복 지정할 수 없습니다.")
    if actor in reviewers or any(ACTORS[x]["role"]!="approver" for x in reviewers):raise HTTPException(422,"자기 결재 없이 팀장·인사 담당으로 결재선을 구성해 주세요.")


def create_document(actor,data):
    check_people(data["reviewers"],data["references"],actor)
    values=validate_fields(data["template_id"],data["fields"])
    src=source(data["template_id"])
    with LOCK:
        state=read()
        if len(state["documents"])>=1000:raise HTTPException(409,"시연 문서 저장 한도에 도달했습니다.")
        if data["kind"]=="report":
            folder=accessible_folder(state,data["folder_id"],actor)
            if actor not in folder["reporters"] or folder["paused"]:raise HTTPException(403,"현재 보고자로 지정된 계정만 작성할 수 있습니다.")
            if data["occurrence"] not in folder["occurrences"] or data["template_id"]!=folder["template_id"]:raise HTTPException(422,"보고 회차와 지정 양식을 확인해 주세요.")
            if any(d.get("folder_id")==folder["id"] and d.get("occurrence")==data["occurrence"] and d["owner"]==actor
                   and in_actor_workspace(d, actor) for d in state["documents"]):
                raise HTTPException(409,"이미 작성 중이거나 제출한 보고가 있습니다. 기존 문서를 열어 주세요.")
        elif data.get("folder_id") or data.get("occurrence"):raise HTTPException(422,"결재문서에는 보고 회차를 지정할 수 없습니다.")
        doc=dict(**data);doc["fields"]=values
        if account := single_login_account():
            doc["demo_account"] = account
        doc.update(id=uid(),owner=actor,department=ACTORS[actor]["department"],status="draft",revision=1,
                   created_at=now(),updated_at=now(),step=0,approvals=[],events=[dict(at=now(),actor=actor,action="draft_created",note="")],
                   attachments=[],submitted_versions=[],source=src,template_revision=REVISION,
                   synthetic=True,official_submission=False,database_ingestion="HOLD")
        if hr_public_forms.public_form('library', data['template_id']):
            doc['public_form_revision'] = hr_public_forms.REVISION
        state["documents"].append(doc);write(state);return detail(doc,actor,state)


def get_document(actor,key):
    with LOCK:
        state=read();return detail(find(state["documents"],key),actor,state)


def update_document(actor,key,expected,changes):
    with LOCK:
        state=read();doc=find(state["documents"],key)
        if not detail(doc,actor,state)["can_edit"]:raise HTTPException(403,"본인의 작성 중·반려·회수 문서만 수정할 수 있습니다.")
        revision(doc,expected)
        check_people(changes["reviewers"],changes["references"],actor)
        changes["fields"]=validate_fields(doc["template_id"],changes["fields"])
        doc.update(changes);event(doc,actor,"draft_saved");write(state);return detail(doc,actor,state)


def transition(actor,key,expected,action,note=""):
    with LOCK:
        state=read();doc=find(state["documents"],key);access=detail(doc,actor,state);revision(doc,expected)
        if action in {"submit","publish"}:
            if not access["can_edit"]:raise HTTPException(403,"작성자만 제출할 수 있습니다.")
            expected_action="submit" if doc["kind"]=="approval" else "publish"
            if action!=expected_action:raise HTTPException(409,"문서 종류에 맞는 제출 기능을 사용해 주세요.")
            validate_fields(doc["template_id"],doc["fields"],True)
            current=source(doc["template_id"])
            if current!=doc["source"]:raise HTTPException(409,"서식 원본의 버전이 달라 제출을 보류했습니다.")
            if can_fill_original(doc['template_id']):
                from .business_pdf import render
                render(doc)  # Check the original form's available space before submission.
            if action=="submit" and not doc["reviewers"]:raise HTTPException(422,"결재자를 한 명 이상 지정해 주세요.")
            if action=="publish":
                folder=accessible_folder(state,doc["folder_id"],actor)
                if folder["paused"] or actor not in folder["reporters"]:raise HTTPException(403,"현재 보고 권한을 확인해 주세요.")
            doc["submitted_versions"].append(dict(revision=doc["revision"],at=now(),title=doc["title"],fields=copy.deepcopy(doc["fields"]),reviewers=doc["reviewers"][:],references=doc["references"][:],attachments=copy.deepcopy(doc["attachments"])))
            doc.update(status="pending" if action=="submit" else "published",step=0,approvals=[])
        elif action=="withdraw":
            if not access["can_withdraw"]:raise HTTPException(403,"진행 중인 본인 기안만 회수할 수 있습니다.")
            if doc["approvals"]:raise HTTPException(409,"이미 결재가 진행되어 회수할 수 없습니다.")
            doc["status"]="withdrawn"
        elif action in {"approve","return"}:
            if not access["can_approve"]:raise HTTPException(403,"현재 차례의 결재자만 처리할 수 있습니다.")
            if action=="return" and not note.strip():raise HTTPException(422,"반려 사유를 입력해 주세요.")
            doc["approvals"].append(dict(actor=actor,action=action,note=note,at=now(),step=doc["step"]))
            if action=="return":doc["status"]="returned"
            elif doc["step"]+1==len(doc["reviewers"]):doc["status"]="approved"
            else:doc["step"]+=1
        else:raise HTTPException(422,"지원하지 않는 처리입니다.")
        event(doc,actor,action,note);write(state);return detail(doc,actor,state)


def attach(actor,key,expected,filename,content,extension):
    import hashlib
    with LOCK:
        state=read();doc=find(state["documents"],key)
        if not detail(doc,actor,state)["can_edit"]:raise HTTPException(403,"수정 가능한 본인 문서에만 첨부할 수 있습니다.")
        revision(doc,expected)
        if len(doc["attachments"])>=5:raise HTTPException(422,"첨부파일은 문서당 5개까지 보관합니다.")
        item=dict(id=uid(),name=filename,bytes=len(content),sha256=hashlib.sha256(content).hexdigest(),extension=extension)
        folder=DATA/"attachments";folder.mkdir(parents=True,exist_ok=True)
        path=folder/(item["id"]+"."+extension);path.write_bytes(content)
        try:
            doc["attachments"].append(item);event(doc,actor,"attachment_added",filename);write(state)
        except Exception:
            path.unlink(missing_ok=True);raise
        return detail(doc,actor,state)


def attachment(actor,key,attachment_id):
    import hashlib
    doc=get_document(actor,key);item=find(doc["attachments"],attachment_id)
    path=DATA/"attachments"/(item["id"]+"."+item["extension"])
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=item["sha256"]:
        raise HTTPException(503,"첨부파일의 무결성을 확인하지 못했습니다.")
    return path,item
