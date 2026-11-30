"""Real local API/JSON/PDF contracts, isolated from HR data and external providers."""
import hashlib
import io
import json
from datetime import date, timedelta

from pypdf import PdfReader
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from operations import business_api as api, business_store as store
from operations.business_catalog import DATA, TEMPLATES, source, validate_fields

P=api.PREFIX


@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setattr(store,"DATA",tmp_path)
    app=FastAPI();app.include_router(api.router)
    with TestClient(app,headers={"Origin":"http://testserver"}) as client:yield client


def login(client,actor="writer"):
    result=client.post(P+"/demo-session",json={"actor_id":actor})
    assert result.status_code==200,result.text
    return result


def fields(key="travel"):
    if key=="travel":return dict(grade="사원",person="김가상",purpose="업무 협의",start="2026-11-23",end="2026-11-24",destination="서울",transfer="철도",cost="10000")
    if key=="weekly":return dict(department="인사팀",person="김가상",start="2026-11-16",end="2026-11-22",performance="서식 원본을 대조했습니다.",plan="업무 흐름을 확인합니다.",risks="없음",help="검토 요청")
    if key=="attendance":return dict(department="인사팀",grade="사원",person="김가상",kind="연가",start="2026-11-23T09:00",end="2026-11-23T18:00",duration="1일",reason="",contact="내선 0000")
    return {r["key"]: ("2026-11-22" if r["type"]=="date" else "일직" if r["key"]=="duty_type" else "09:00" if r["type"]=="time" else "가상 기록") for r in TEMPLATES[key]["fields"]}


def draft(client,key="travel",**changes):
    body=dict(title="가상 출장 검토",template_id=key,kind="approval",fields=fields(key),reviewers=["lead","hr"],references=["observer"],visibility="participants")
    result=client.post(P+"/documents",json={**body,**changes});assert result.status_code==201,result.text
    return result.json()


def action(client,doc,action,**changes):
    return client.post(f"{P}/documents/{doc['id']}/actions",json=dict(revision=doc["revision"],action=action,note="",confirmed=True,**changes))


def test_public_form_catalog_and_legacy_document_download(client):
    login(client)
    catalog = client.get(P+'/catalog').json()['templates']
    expense = next(row for row in catalog if row['id']=='expense')
    assert expense['public_form']['kind']=='adapted'
    assert expense['source']['reference_only']
    assert expense['fields'][0]['section']=='품의 정보'
    blank = client.get(P+'/templates/expense/blank/pdf').raise_for_status()
    assert hashlib.sha256(blank.content).hexdigest()==expense['source']['files']['pdf']['sha256']

    doc = draft(client, 'career_break', fields=dict(
        department='인사팀', person='김가상', leave_kind='기타', start='2026-12-01', end='2026-12-15',
        reason='가족 돌봄', handover='운영 담당에게 인수인계'))
    path = P+f'/documents/{doc["id"]}/pdf'
    pdf = client.get(path).raise_for_status()
    pages = PdfReader(io.BytesIO(pdf.content)).pages
    assert len(pages)>=2 and int(pages[0].cropbox.width)==420
    state = store.read()
    del state['documents'][0]['public_form_revision']
    store.write(state)
    old = client.get(path).raise_for_status()
    assert int(PdfReader(io.BytesIO(old.content)).pages[0].cropbox.width)==420


def folder(client,**changes):
    body=dict(title="주간보고",reporters=["writer","colleague"],references=["observer"],privacy="self",start_date=date.today().isoformat(),frequency="weekly")
    response=client.post(P+"/folders",json={**body,**changes});assert response.status_code==201,response.text
    return response.json()


def test_catalog_public_sources_hash_and_hold(client):
    result=client.get(P+"/catalog").json()
    assert result["mode"]=="LOCAL_MOCK" and result["database_ingestion"]=="HOLD" and result["external_database_writes"]==0
    assert len(result["templates"])==15
    for key in ["travel","attendance","duty"]:
        record=source(key);assert record["ktcs_approved"] is False
        for row in record["files"].values():assert hashlib.sha256((DATA/row["path"]).read_bytes()).hexdigest()==row["sha256"]
    assert source("weekly")["provenance"]=="KLINK_ORIGINAL_MOCK"
    assert not (store.DATA/"state.json").exists()


def test_session_required_cookie_and_forged_role(client):
    assert client.get(P+"/workspace").status_code==401
    assert client.post(P+"/demo-session",json={"actor_id":"real_admin"}).status_code==422
    result=login(client);cookie=result.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie
    assert result.json()["production_authorized"] is False
    client.cookies.set(api.COOKIE,"forged")
    assert client.get(P+"/session").status_code==401


@pytest.mark.parametrize("origin",["https://evil.invalid","null",""])
def test_cross_origin_denied(client,origin):
    assert client.post(P+"/demo-session",json={"actor_id":"writer"},headers={"Origin":origin}).status_code==403


def test_host_boundary(client):
    assert client.get(P+"/catalog",headers={"Host":"attacker.invalid"}).status_code==403


def test_draft_incomplete_and_required_submission(client):
    login(client);doc=draft(client,fields={})
    assert action(client,doc,"submit").status_code==422
    assert client.get(f"{P}/documents/{doc['id']}").json()["status"]=="draft"
    assert draft(client,reviewers=[]) # incomplete approval line is permitted until submit
    doc=draft(client,reviewers=[]);assert action(client,doc,"submit").status_code==422


def test_extra_field_self_approval_and_unknown_template(client):
    login(client)
    with pytest.raises(Exception):validate_fields("travel",{"invented":"value"})
    body=dict(title="bad",template_id="travel",fields=fields(),reviewers=["writer"],owner="lead")
    assert client.post(P+"/documents",json=body).status_code==422
    body.pop("owner");assert client.post(P+"/documents",json=body).status_code==422
    body["reviewers"]=["lead","lead"];assert client.post(P+"/documents",json=body).status_code==422


@pytest.mark.parametrize("template",["travel","weekly"])
def test_sequential_approval_no_skipping_no_duplicate(client,template):
    login(client);doc=draft(client,template)
    assert action(client,doc,"approve").status_code==403
    doc=action(client,doc,"submit").json()
    login(client,"hr");assert action(client,doc,"approve").status_code==403
    login(client,"lead");approved=action(client,doc,"approve");assert approved.status_code==200
    first=approved.json();assert first["step"]==1 and first["status"]=="pending"
    assert action(client,doc,"approve").status_code==409
    login(client,"hr");last=action(client,first,"approve");assert last.status_code==200
    assert last.json()["status"]=="approved"
    assert action(client,last.json(),"approve").status_code==403
    login(client);assert action(client,last.json(),"withdraw").status_code==403


def test_return_reason_resubmit_archive(client):
    login(client);doc=action(client,draft(client),"submit").json()
    login(client,"lead");assert action(client,doc,"return").status_code==422
    response=client.post(f"{P}/documents/{doc['id']}/actions",json=dict(revision=doc["revision"],action="return",note="목적 보완",confirmed=True))
    assert response.status_code==200;returned=response.json();assert returned["status"]=="returned"
    login(client);body={k:returned[k] for k in ["title","fields","reviewers","references","visibility","revision"]};body["fields"]["purpose"]="상세 업무 협의"
    saved=client.put(f"{P}/documents/{doc['id']}",json=body).json();second=action(client,saved,"submit").json()
    assert len(second["submitted_versions"])==2
    assert second["submitted_versions"][0]["fields"]["purpose"]=="업무 협의"
    assert second["submitted_versions"][1]["fields"]["purpose"]=="상세 업무 협의"
    assert second["step"]==0 and second["approvals"]==[]


def test_draft_privacy_then_reference_and_department_access(client):
    login(client);doc=draft(client)
    login(client,"observer");assert client.get(f"{P}/documents/{doc['id']}").status_code==404
    login(client);doc=action(client,doc,"submit").json()
    login(client,"observer");assert client.get(f"{P}/documents/{doc['id']}").status_code==200
    assert action(client,doc,"approve").status_code==403
    login(client,"colleague");assert client.get(f"{P}/documents/{doc['id']}").status_code==404
    assert not client.get(P+"/workspace").json()["documents"]


def test_withdraw_only_before_first_approval(client):
    login(client);doc=action(client,draft(client),"submit").json()
    withdrawn=action(client,doc,"withdraw");assert withdrawn.json()["status"]=="withdrawn"
    doc=action(client,withdrawn.json(),"submit").json();login(client,"lead");doc=action(client,doc,"approve").json()
    login(client);assert action(client,doc,"withdraw").status_code==409


@pytest.mark.parametrize("key",["travel","attendance","duty"])
def test_pdf_generation_and_public_layout_pages(client,key):
    login(client);doc=draft(client,key)
    response=client.get(f"{P}/documents/{doc['id']}/pdf")
    assert response.status_code==200,response.text[:200] if response.status_code!=200 else ""
    assert response.content.startswith(b"%PDF-")
    pdf=PdfReader(io.BytesIO(response.content))
    text="\n".join(page.extract_text() for page in pdf.pages)
    assert "K:LINK" in text
    assert len(pdf.pages)>= (3 if key=="duty" else 2)
    if key=="attendance":assert "사유란은 기재하지 않음" in text
    original=client.get(f"{P}/templates/{key}/original/pdf")
    assert hashlib.sha256(original.content).hexdigest()==source(key)["files"]["pdf"]["sha256"]


def test_source_tamper_fails_closed(client,monkeypatch,tmp_path):
    from operations import business_catalog
    login(client);doc=draft(client)
    fake=tmp_path/"sources";fake.mkdir();(fake/"sources.json").write_bytes((DATA/"sources.json").read_bytes())
    monkeypatch.setattr(business_catalog,"DATA",fake)
    assert action(client,doc,"submit").status_code==503
    assert client.get(f"{P}/documents/{doc['id']}/pdf").status_code==503


def test_attachment_roundtrip_and_isolation(client):
    login(client);doc=draft(client)
    result=client.post(f"{P}/documents/{doc['id']}/attachments",data={"revision":doc["revision"]},files={"file":("note.txt",b"synthetic attachment","text/plain")})
    assert result.status_code==200,result.text
    item=result.json()["attachments"][0];url=f"{P}/documents/{doc['id']}/attachments/{item['id']}"
    assert client.get(url).content==b"synthetic attachment"
    login(client,"observer");assert client.get(url).status_code==404
    login(client);doc=action(client,result.json(),"submit").json()
    result=client.post(f"{P}/documents/{doc['id']}/attachments",data={"revision":doc["revision"]},files={"file":("other.txt",b"content","text/plain")})
    assert result.status_code==403


@pytest.mark.parametrize("filename,content,expected",[("bad.pdf",b"not a pdf",422),("x.html",b"<script>x</script>",422),("bad.txt",b"\xff",422),("large.txt",b"x"*(5*1024*1024+1),413)],ids=["malformed-pdf","unsupported-html","invalid-utf8","oversized"])
def test_invalid_attachments(client,filename,content,expected):
    login(client);doc=draft(client)
    result=client.post(f"{P}/documents/{doc['id']}/attachments",data={"revision":doc["revision"]},files={"file":(filename,content)})
    assert result.status_code==expected


def test_report_flow_completion_privacy_pause(client):
    login(client);f=folder(client)
    f=client.post(f"{P}/folders/{f['id']}/generate",json=dict(revision=f["revision"],through=date.today().isoformat())).json()
    doc=draft(client,"weekly",kind="report",folder_id=f["id"],occurrence=f["occurrences"][0],reviewers=[])
    assert action(client,doc,"submit").status_code==409
    published=action(client,doc,"publish");assert published.status_code==200
    assert published.json()["status"]=="published"
    login(client,"colleague");assert not client.get(P+"/workspace").json()["documents"]
    view=client.get(P+"/workspace").json()["folders"][0]
    assert view["reporters"]==["colleague"] and view["completion"][f["occurrences"][0]]==[]
    assert client.post(f"{P}/folders/{f['id']}/generate",json=dict(revision=f["revision"],through=date.today().isoformat())).status_code==403
    doc=draft(client,"weekly",kind="report",folder_id=f["id"],occurrence=f["occurrences"][0],reviewers=[])
    login(client);f=client.patch(f"{P}/folders/{f['id']}",json=dict(revision=f["revision"],paused=True,privacy="self")).json()
    login(client,"colleague");assert action(client,doc,"publish").status_code==403
    login(client,"observer");assert len(client.get(P+"/workspace").json()["documents"])==1


def test_month_end_recurrence_idempotent_and_future_rejected(client):
    login(client);f=folder(client,start_date="2026-01-31",frequency="monthly")
    response=client.post(f"{P}/folders/{f['id']}/generate",json=dict(revision=1,through="2026-04-30"));assert response.status_code==200
    f=response.json();assert f["occurrences"]==["2026-01-31","2026-02-28","2026-03-31","2026-04-30"]
    repeated=client.post(f"{P}/folders/{f['id']}/generate",json=dict(revision=f["revision"],through="2026-04-30")).json()
    assert repeated["occurrences"]==f["occurrences"]
    assert client.post(f"{P}/folders/{f['id']}/generate",json=dict(revision=repeated["revision"],through=(date.today()+timedelta(days=10)).isoformat())).status_code==422


def test_source_reason_rule_date_order_and_json_corruption(client):
    with pytest.raises(Exception):validate_fields("attendance",{**fields("attendance"),"reason":"제외해야 하는 사유"},True)
    with pytest.raises(Exception):validate_fields("travel",{**fields(),"end":"2026-01-01"},True)
    login(client);doc=draft(client);assert (store.DATA/"state.json").is_file()
    assert json.loads((store.DATA/"state.json").read_text(encoding="utf-8"))["documents"][0]["id"]==doc["id"]
    (store.DATA/"state.json").write_text("broken",encoding="utf-8")
    assert client.get(P+"/workspace").status_code==503


def test_stale_save_and_pending_content_immutable(client):
    login(client);doc=draft(client)
    body={k:doc[k] for k in ["title","fields","reviewers","references","visibility","revision"]}
    body["title"]="최신 기안"
    fresh=client.put(f"{P}/documents/{doc['id']}",json=body).json()
    body["title"]="과거 화면의 덮어쓰기"
    assert client.put(f"{P}/documents/{doc['id']}",json=body).status_code==409
    assert client.get(f"{P}/documents/{doc['id']}").json()["title"]=="최신 기안"
    submitted=action(client,fresh,"submit").json();body["revision"]=submitted["revision"]
    assert client.put(f"{P}/documents/{doc['id']}",json=body).status_code==403


def test_report_duplicate_and_published_immutable(client):
    login(client);f=folder(client)
    f=client.post(f"{P}/folders/{f['id']}/generate",json=dict(revision=1,through=date.today().isoformat())).json()
    d=draft(client,"weekly",kind="report",folder_id=f["id"],occurrence=f["occurrences"][0],reviewers=[])
    body=dict(title="중복 보고",template_id="weekly",kind="report",folder_id=f["id"],occurrence=f["occurrences"][0],fields=fields("weekly"))
    assert client.post(P+"/documents",json=body).status_code==409
    published=action(client,d,"publish").json()
    assert client.get(f"{P}/documents/{d['id']}/pdf").status_code==404
    update={k:published[k] for k in ["title","fields","reviewers","references","visibility","revision"]}
    assert client.put(f"{P}/documents/{d['id']}",json=update).status_code==403


def test_duty_back_values_within_body_cells(client):
    login(client);values=fields("duty");values.update(patrol_note="PATROL_MARK",contact_org="ORG_MARK",anomaly="ANOMALY_MARK")
    d=draft(client,"duty",fields=values)
    response=client.get(f"{P}/documents/{d['id']}/pdf");assert response.status_code==200
    pdf=PdfReader(io.BytesIO(response.content));page=pdf.pages[1];positions={}
    def visit(text,cm,tm,font,size):
        for marker in ["PATROL_MARK","ORG_MARK","ANOMALY_MARK"]:
            # The replacement font can wrap a marker inside its narrow cell.
            if text.strip() and marker.startswith(text.strip()):
                positions.setdefault(marker,[]).append((cm[4]+tm[4],float(page.mediabox.height)-cm[5]-tm[5]))
    page.extract_text(visitor_text=visit)
    for marker in ["PATROL_MARK","ORG_MARK","ANOMALY_MARK"]:
        assert marker in ''.join(page.extract_text().split())
    assert len(positions["PATROL_MARK"])==1
    assert positions["PATROL_MARK"][0][1]>204
    assert 366<positions["ORG_MARK"][0][1]<397
    assert positions["ANOMALY_MARK"][0][0]>470
    assert len(response.content)<1024*1024
