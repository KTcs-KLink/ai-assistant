"""Regression checks for account ownership, draft state changes and the unified tools."""
from datetime import date
from io import BytesIO
import json
from uuid import uuid4
from zipfile import ZipFile

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from server import benefits_api, hr_employee_work, hr_identity, hr_runtime, hr_tools
from server.tests.test_hr_welfare import originals
from server import hr_recruitment, hr_recruitment_api, hr_recruitment_media, hr_work_api, hr_work_catalog, hr_work_media, hr_work_store
from server import hr_recruitment_autofill


WORK = '/api/benefits/hr/work'
ROUTE = '/api/benefits/hr/assistant-route'
RECRUITMENT = WORK+'/recruitment'
CAREERS = '/api/benefits/hr/careers'
RECRUITMENT_REVIEW = '/api/control/admin/recruitment-approvals'
RECRUITMENT_TEMPLATES = '/api/control/admin/recruitment-templates'

JOB_DETAILS = """데이터팀에서 데이터 분석가를 정규직으로 뽑습니다.
업무는 운영 지표 분석과 보고서 작성입니다.
지원 자격은 SQL 사용 경험입니다.
접수 기간은 12월 1일부터 15일까지.
지원 방법은 홈페이지 온라인 접수예요."""


@pytest.fixture
def recruitment_operator(tmp_path,monkeypatch,client):
    from functools import partial
    from types import SimpleNamespace
    import httpx
    from operations import service, store, local_employee
    monkeypatch.setattr(store,'DATA',tmp_path)
    monkeypatch.setattr(store,'DB',tmp_path/'operations.sqlite3')
    store.init()
    portal=client('hr.a')
    transport=httpx.ASGITransport(app=portal.app)
    monkeypatch.setattr(local_employee,'httpx',SimpleNamespace(AsyncClient=partial(httpx.AsyncClient,transport=transport),HTTPError=httpx.HTTPError))
    operator=TestClient(service.app,headers={'Origin':'http://testserver'})
    operator.cookies.update(portal.cookies)
    return operator


def recruit_login(operator,role='hr_admin'):
    return operator.post('/api/control/session/demo',json={'role':role}).raise_for_status().json()


def recruit_decision(operator,notice,decision='approved',note='',**options):
    return operator.post(RECRUITMENT_REVIEW+'/'+notice['id'],json={
        'revision':notice['revision'],'decision':decision,'confirmed':True,'note':note,**options,
    })


def test_recruitment_content_only_requires_staff_confirmation_before_publishing(client,recruitment_operator):
    owner,other,guest=client('hr.a'),client('hr.b'),client('guest')
    operator=recruitment_operator
    prompt=JOB_DETAILS
    before={item['id'] for item in guest.get(CAREERS).json()['items']}
    assert guest.post(RECRUITMENT,json={'prompt':prompt}).status_code==403
    assert other.post(RECRUITMENT,json={'prompt':prompt}).status_code==403
    assert {item['id'] for item in guest.get(CAREERS).json()['items']}==before
    result=owner.post(RECRUITMENT,json={'prompt':prompt}).raise_for_status().json()
    assert (result['status'],result['theme'],result['phase'])==('pending_review','signature','접수 예정')
    assert result['design']=={'layout':'technical','title_palette':True}
    assert result['approval']['state']=='pending' and result['url'] is None
    assert result['values']==dict(department='데이터팀',role='데이터 분석가',employment='정규직',
        duties='운영 지표 분석과 보고서 작성',requirements='SQL 사용 경험',start='2026-12-01',
        end='2026-12-15',apply='홈페이지 온라인 접수')
    duplicate=owner.post(RECRUITMENT,json={'prompt':prompt}).raise_for_status().json()
    assert (duplicate['id'],duplicate['revision'])==(result['id'],result['revision'])
    assert guest.get(CAREERS+'/'+result['id']).status_code==404
    assert owner.get(RECRUITMENT+'/'+result['id']).json()['status']=='pending_review'
    assert other.get(RECRUITMENT+'/'+result['id']).status_code==403
    assert recruit_decision(operator,result).status_code==401
    assert operator.post('/api/control/session/demo',json={'role':'data_admin'}).status_code==403
    reviewer=recruit_login(operator)
    current=operator.get(RECRUITMENT_REVIEW+'/'+result['id']).raise_for_status().json()
    assert current['values']==result['values'] and current['theme']==result['theme']
    assert current['design']==result['design']
    published=recruit_decision(operator,result).raise_for_status().json()
    assert published['status']=='published' and published['approval']['reviewer']==reviewer['actor']
    assert recruit_decision(operator,result).raise_for_status().json()['published_at']==published['published_at']
    assert owner.get(RECRUITMENT).json()['notice']['url']==published['url']
    public=guest.get(CAREERS+'/'+result['id']).raise_for_status().json()
    assert public['url']==published['url'] and public['values']==result['values']
    assert public['design']==result['design']
    assert not {'owner','status','can_request_review','revision','fields','auto_review','approval','applicant'} & public.keys()
    assert {item['id'] for item in guest.get(CAREERS).json()['items']}==before|{result['id']}
    path=RECRUITMENT+'/'+result['id']+'/withdraw'
    assert other.post(path,json={'revision':result['revision']}).status_code==403
    assert owner.post(path,json={'revision':result['revision']}).json()['status']=='withdrawn'
    assert guest.get(CAREERS+'/'+result['id']).status_code==404


def test_recruitment_missing_fields_and_hold_never_publish_without_approval(client,recruitment_operator):
    owner,other,guest=client('hr.a'),client('hr.b'),client('guest')
    operator=recruitment_operator
    recruit_login(operator)
    partial="""채용공고를 작성하고 홈페이지에 게시해줘.
직무: 교육 운영 담당자
부서: 인재개발팀
고용 형태: 기간제
주요 업무: 교육 일정 관리
접수 기간: 2026-12-02 ~ 2026-12-09"""
    draft=owner.post(RECRUITMENT,json={'prompt':partial}).raise_for_status().json()
    assert draft['status']=='draft' and draft['auto_review']
    assert draft['design']=={'layout':'people','title_palette':True}
    assert draft['missing']==['지원 요건','지원 방법']
    assert operator.get(RECRUITMENT_REVIEW+'/'+draft['id']).status_code==404
    answer=dict(notice_id=draft['id'],revision=draft['revision'],prompt='지원 요건: 일정 관리 경험\n지원 방법: 채용 홈페이지 온라인 접수')
    assert other.post(RECRUITMENT,json=answer).status_code==403
    result=owner.post(RECRUITMENT,json=answer).raise_for_status().json()
    assert result['status']=='pending_review' and result['id']==draft['id']
    assert guest.get(CAREERS+'/'+draft['id']).status_code==404
    assert recruit_decision(operator,result,'returned','').status_code==422
    sent_back=recruit_decision(operator,result,'returned','업무 범위를 확인해 주세요.').raise_for_status().json()
    assert sent_back['status']=='returned' and not sent_back['auto_review']
    assert owner.get(RECRUITMENT+'/'+draft['id']).json()['approval']['note']=='업무 범위를 확인해 주세요.'
    assert guest.get(CAREERS+'/'+draft['id']).status_code==404
    another=owner.post(RECRUITMENT,json={'prompt':partial.replace('교육 운영 담당자','교육 기획 담당자')}).json()
    held=owner.post(RECRUITMENT,json={**answer,'notice_id':another['id'],'revision':another['revision'],
        'prompt':'홈페이지에는 올리지 말아줘.\n'+answer['prompt']}).raise_for_status().json()
    assert held['status']=='draft' and not held['auto_review'] and not held['missing']
    assert guest.get(CAREERS+'/'+held['id']).status_code==404
    assert owner.post(RECRUITMENT,json={'prompt':partial+'\n지원 방법: name@example.test'}).status_code==422


def test_recruitment_edits_invalidate_previous_approval_and_legacy_publish_only_requests_review(client,recruitment_operator):
    owner,guest=client('hr.a'),client('guest')
    operator=recruitment_operator
    recruit_login(operator)
    draft=owner.post(RECRUITMENT,json={'prompt':'채용공고 초안만 작성해줘.\n'+JOB_DETAILS.replace(
        '데이터 분석가','데이터 운영 담당자')}).raise_for_status().json()
    assert draft['status']=='draft' and not draft['auto_review']
    assert guest.get(CAREERS+'/'+draft['id']).status_code==404
    edit=dict(values={**draft['values'],'apply':'채용 사이트 온라인 접수'},theme='paper',revision=draft['revision'])
    path=RECRUITMENT+'/'+draft['id']
    saved=owner.put(path,json=edit).raise_for_status().json()
    assert saved['status']=='draft' and saved['theme']=='paper'
    assert owner.put(path,json={**edit,'publish':True}).status_code==409
    pending=owner.put(path,json={**edit,'revision':saved['revision'],'publish':True}).raise_for_status().json()
    assert pending['status']=='pending_review' and pending['id']==draft['id']
    assert guest.get(CAREERS+'/'+draft['id']).status_code==404
    changed=owner.put(path,json={**edit,'theme':'midnight','revision':pending['revision']}).raise_for_status().json()
    assert changed['status']=='pending_review' and changed['revision']>pending['revision']
    assert changed['design']=={'layout':'technical','title_palette':False}
    assert recruit_decision(operator,pending).status_code==409
    assert guest.get(CAREERS+'/'+draft['id']).status_code==404
    renamed=owner.post(RECRUITMENT,json={'notice_id':draft['id'],'revision':changed['revision'],
        'prompt':'공고 제목: 고객 상담 매니저 모집'}).raise_for_status().json()
    assert renamed['title']=='고객 상담 매니저 모집' and renamed['theme']=='midnight'
    assert renamed['design']=={'layout':'customer','title_palette':False}
    assert recruit_decision(operator,changed).status_code==409
    automatic=owner.post(RECRUITMENT,json={'notice_id':draft['id'],'revision':renamed['revision'],
        'prompt':'제목에 맞춰 디자인해줘'}).raise_for_status().json()
    assert automatic['design']=={'layout':'customer','title_palette':True}
    assert recruit_decision(operator,renamed).status_code==409
    final=recruit_decision(operator,automatic).raise_for_status().json()
    assert final['status']=='published' and final['id']==draft['id']
    assert guest.get(CAREERS+'/'+draft['id']).raise_for_status().json()['design']==automatic['design']


def test_recruitment_design_migration_preserves_a_pending_legacy_approval(client,recruitment_operator):
    owner,guest=client('hr.a'),client('guest')
    operator=recruitment_operator
    recruit_login(operator)
    pending=owner.post(RECRUITMENT,json={'prompt':JOB_DETAILS}).raise_for_status().json()
    digest=hr_recruitment.notice_digest(pending['theme'],pending['values'],'')
    with hr_work_store.connection(write=True) as conn:
        conn.execute('ALTER TABLE hr_recruitment_notice DROP COLUMN design')
        conn.execute('ALTER TABLE hr_recruitment_approval DROP COLUMN design')
        conn.execute('UPDATE hr_recruitment_notice SET digest=? WHERE id=?',(digest,pending['id']))
        conn.execute('UPDATE hr_recruitment_approval SET digest=? WHERE notice_id=?',(digest,pending['id']))

    path=RECRUITMENT_REVIEW+'/'+pending['id']
    legacy=operator.get(path).raise_for_status().json()
    assert legacy['revision']==pending['revision'] and legacy['design'] is None
    assert recruit_decision(operator,legacy).raise_for_status().json()['status']=='published'
    public=guest.get(CAREERS+'/'+pending['id']).raise_for_status().json()
    assert public['values']==pending['values'] and public['design'] is None


def test_recruitment_standard_template_publishes_only_the_reviewed_artwork(client,recruitment_operator,monkeypatch):
    monkeypatch.setenv('KLINK_RECRUITMENT_IMAGES','1')
    owner,other,guest=client('hr.a'),client('hr.b'),client('guest')
    recruit_login(recruitment_operator)
    details=JOB_DETAILS+'\n급여: 회사 내규\n근무시간: 주 5일 09:00~18:00\n우대 조건: 운영 보고서 작성 경험\n전형 절차: 서류 → 면접\n제출 서류: 이력서'
    draft=owner.post(RECRUITMENT,json={'prompt':details}).raise_for_status().json()
    role_path=RECRUITMENT+'/'+draft['id']
    assert draft['design']=={'layout':'standard-v2','title_palette':False}
    assert draft['artwork_state']=='queued' and draft['status']=='draft' and draft['auto_review']
    assert draft['values']['hours']=='주 5일 09:00~18:00' and draft['values']['documents']=='이력서'
    assert recruitment_operator.get(RECRUITMENT_REVIEW+'/'+draft['id']).status_code==404
    first=hr_recruitment.claim_image()
    assert first['title']=='데이터 분석가 채용' and first['category']=='technical'
    hr_recruitment.complete_image(first['id'],failure='connection')
    assert owner.get(role_path).json()['artwork_state']=='failed'
    assert other.post(role_path+'/image',json={'revision':draft['revision']}).status_code==403
    retry=owner.post(role_path+'/image',json={'revision':draft['revision']}).raise_for_status().json()
    assert retry['revision']>draft['revision'] and retry['artwork_state']=='queued'

    def finish(color):
        job=hr_recruitment.claim_image()
        with BytesIO() as buffer:
            Image.new('RGB',(24,16),color).save(buffer,format='PNG')
            artwork=hr_recruitment_media.validate_artwork(buffer.getvalue())
        hr_recruitment.complete_image(job['id'],artwork)
        return job,artwork

    second,_=finish('navy')
    pending=owner.get(role_path).raise_for_status().json()
    assert pending['status']=='pending_review' and pending['image']['url'].endswith(second['id'])
    renewed=owner.post(role_path+'/image',json={'revision':pending['revision']}).raise_for_status().json()
    assert renewed['status']=='draft' and renewed['image'] is None
    assert recruit_decision(recruitment_operator,pending).status_code in {404,409}
    current,artwork=finish('teal')
    reviewed=recruitment_operator.get(RECRUITMENT_REVIEW+'/'+draft['id']).raise_for_status().json()
    assert reviewed['status']=='pending_review' and reviewed['image']['url'].endswith(current['id'])
    assert recruitment_operator.get(reviewed['image']['url']).content==artwork.data
    image_download=reviewed['image']['url']+'?download=true'
    assert recruitment_operator.get(image_download).status_code==404
    mine=owner.get(role_path).raise_for_status().json()
    assert owner.get(mine['image']['url']).content==artwork.data
    assert other.get(mine['image']['url']).status_code==403
    public_image=CAREERS+'/'+draft['id']+'/image/'+current['id']
    assert guest.get(public_image).status_code==404
    assert guest.get(public_image,params={'download':'true'}).status_code==404
    approval=recruit_decision(recruitment_operator,reviewed,note='게시용 원고 확인',
        publish_to_site=False).raise_for_status().json()
    assert approval['status']=='approved' and approval['url'] is None
    assert owner.get(role_path).raise_for_status().json()['status']=='approved'
    assert guest.get(CAREERS+'/'+draft['id']).status_code==404
    assert guest.get(public_image).status_code==404
    assert owner.post(role_path+'/image',json={'revision':approval['revision']}).status_code==409
    approved_image=recruitment_operator.get(image_download).raise_for_status()
    assert approved_image.content==artwork.data and 'attachment;' in approved_image.headers['Content-Disposition']
    assert recruit_decision(recruitment_operator,approval,publish_to_site=False).json()['approval']==approval['approval']
    posted=recruit_decision(recruitment_operator,approval).raise_for_status().json()
    assert posted['status']=='published' and posted['approval']==approval['approval']
    public=guest.get(CAREERS+'/'+draft['id']).raise_for_status().json()
    response=guest.get(public_image).raise_for_status()
    assert public['image']['url']==public_image and response.content==artwork.data
    assert response.headers['Content-Type']=='image/png'
    download=guest.get(public_image,params={'download':'true'}).raise_for_status()
    assert download.content==artwork.data
    assert download.headers['Content-Disposition']==f'attachment; filename="recruitment-{draft["id"][:8]}-cover.png"'
    assert guest.get(CAREERS+'/'+draft['id']+'/image/'+second['id']).status_code==404

    other_role=owner.post(RECRUITMENT,json={'prompt':JOB_DETAILS.replace('데이터 분석가','전자계약 고객 상담사')}).raise_for_status().json()
    assert other_role['design']==draft['design'] and other_role['artwork_state']=='queued'
    assert hr_recruitment.claim_image()['category']=='customer'


def test_recruitment_repeated_brief_creates_fresh_artwork_per_chat_turn(client,monkeypatch):
    monkeypatch.setenv('KLINK_RECRUITMENT_IMAGES','1')
    owner=client('hr.a')
    payload={'prompt':JOB_DETAILS,'request_id':str(uuid4())}
    first=owner.post(RECRUITMENT,json=payload).raise_for_status().json()
    retry=owner.post(RECRUITMENT,json=payload).raise_for_status().json()
    second=owner.post(RECRUITMENT,json={**payload,'request_id':str(uuid4())}).raise_for_status().json()
    assert retry['id']==first['id'] and retry['revision']==first['revision']
    assert second['id']!=first['id'] and second['values']==first['values']
    assert second['design']==first['design']
    assert first['design']['layout']==hr_recruitment.STANDARD_DESIGN['layout']
    assert first['design']['reference']['id']=='50387087'
    assert first['artwork_state']==second['artwork_state']=='queued'
    first_image=hr_recruitment.claim_image()
    second_image=hr_recruitment.claim_image()
    assert first_image['id']!=second_image['id'] and first_image['title']==second_image['title']
    assert hr_recruitment.claim_image() is None


def test_recruitment_narrative_uses_saved_reference_and_only_supplied_fields(client,monkeypatch):
    owner,guest=client('hr.a'),client('guest')
    assert guest.get(RECRUITMENT+'/references').status_code==403
    refs=owner.get(RECRUITMENT+'/references').raise_for_status().json()['items']
    assert {row['id'] for row in refs}=={'50292071','50415944','50387087'}
    assert all(row['posted_on']<=row['checked_on']<=row['closes_on'] for row in refs)
    captures=[]

    def extract(text,labels,missing):
        captures.append((text,missing))
        if '온라인에서 이력서' in text:
            return {'apply':'온라인에서 이력서','_period':'12월 7일부터 18일까지'}
        return {'department':'시연 교육팀','role':'상담 품질 강사','headcount':'두 명',
                'employment':'계약직','duties':'신입 상담 교육','requirements':'교육 운영 경험',
                'pay':'280만원'}

    monkeypatch.setattr(hr_recruitment.brief,'extract',extract)
    details=('시연 교육팀에서 상담 품질 강사 두 명을 계약직으로 뽑습니다. '
             '신입 상담 교육을 맡고 교육 운영 경험이 있으면 지원 가능해요. 월급은 280만원이에요. 채용공고를 써줘.')
    draft=owner.post(RECRUITMENT,json={'prompt':details,'request_id':str(uuid4())}).raise_for_status().json()
    assert draft['values']==dict(department='시연 교육팀',role='상담 품질 강사',headcount='2',
        employment='계약직',duties='신입 상담 교육',requirements='교육 운영 경험',pay='월 280만원')
    assert draft['design']['reference']['id']=='50415944'
    assert draft['missing']==['시작일','종료일','지원 방법'] and '급여' not in draft['missing']
    result=owner.post(RECRUITMENT,json={'prompt':'12월 7일부터 18일까지 온라인에서 이력서를 받을게요.',
        'notice_id':draft['id'],'revision':draft['revision']}).raise_for_status().json()
    assert captures[-1][1]==draft['missing']
    assert result['status']=='pending_review' and not result['missing']
    assert result['values']['end']=='2026-12-18' and result['values']['headcount']=='2'
    assert result['design']['reference']['id']=='50415944'
    explicit=owner.put(RECRUITMENT+'/'+draft['id'],json={'values':result['values'],'revision':result['revision'],
        'reference_id':'50292071'}).raise_for_status().json()
    assert explicit['design']['reference']['id']=='50292071' and explicit['design']['reference_locked']
    assert explicit['values']==result['values']


def test_recruitment_role_reply_fills_private_form_proposals_before_review(client,recruitment_operator,monkeypatch):
    owner,other=client('hr.a'),client('hr.b')
    recruit_login(recruitment_operator)
    seen = []
    proposals = {'introduction':'안정적인 서비스 운영을 함께 개선할 분을 모십니다.','duties':'배포 파이프라인을 운영합니다.',
                 'requirements':'배포 자동화 경험','preferred':'관측성 도구 활용 경험',
                 'steps':'서류 검토 → 기술 면접','documents':'이력서와 프로젝트 소개'}

    def generate(role):
        seen.append(role)
        return {**proposals,'pay':'이전 공고 급여'}

    monkeypatch.setattr(hr_recruitment_autofill,'generate',generate)
    refs=owner.get(RECRUITMENT+'/references').raise_for_status().json()['items']
    for ref in refs:
        form_keys=[key for group in ref['form_sections'].values() for key in group]
        assert len(form_keys)==len(hr_recruitment.FIELDS) and set(form_keys)==hr_recruitment.FIELD_BY_KEY.keys()
    start=owner.post(RECRUITMENT,json={'prompt':'채용공고 작성해줘','request_id':str(uuid4())}).raise_for_status().json()
    assert not start['values'] and not start['auto_review'] and not seen
    answer={'prompt':'DevOps 엔지니어','notice_id':start['id'],'revision':start['revision']}
    assert other.post(RECRUITMENT,json=answer).status_code==403 and not seen
    guided=owner.post(RECRUITMENT,json=answer).raise_for_status().json()
    path=RECRUITMENT+'/'+guided['id']
    assert seen==['DevOps 엔지니어'] and guided['id']==start['id']
    assert guided['design']['reference']['id']=='50387087'
    assert guided['design']['reference']['source_layout']=='development-red-v1'
    assert guided['design']['reference']['form_sections']['recruitment'][3:5]==['duties','requirements']
    assert guided['values']=={'role':'DevOps 엔지니어'} and guided['role_proposals']==proposals
    assert not guided['auto_review'] and guided['approval'] is None
    assert owner.get(path).json()['role_proposals']==proposals
    assert other.get(path).status_code==403
    populated=owner.post(RECRUITMENT,json={**answer,'revision':guided['revision'],
        'prompt':'부서: 플랫폼팀\n고용 형태: 정규직\n접수 기간: 2026-12-02 ~ 2026-12-09\n지원 방법: 홈페이지 온라인 접수'}
        ).raise_for_status().json()
    assert populated['status']=='draft' and populated['role_proposals']==proposals
    assert recruitment_operator.get(RECRUITMENT_REVIEW+'/'+guided['id']).status_code==404
    accepted=owner.put(path,json={'values':{**populated['values'],**proposals},'revision':populated['revision']}
        ).raise_for_status().json()
    assert accepted['values']['duties']==proposals['duties'] and accepted['role_proposals']=={}
    assert accepted['status']=='draft' and accepted['approval'] is None and 'pay' not in accepted['values']
    reviewing=owner.put(path,json={'values':accepted['values'],'revision':accepted['revision'],'request_review':True}
        ).raise_for_status().json()
    assert reviewing['status']=='pending_review'
    review=recruitment_operator.get(RECRUITMENT_REVIEW+'/'+guided['id']).raise_for_status().json()
    assert review['values']==accepted['values'] and 'role_proposals' not in review


@pytest.mark.parametrize(('role','reference','layout','image_size'), [
    ('고객센터 상담원','50292071','customer-blue-v1','1024x1536'),
    ('CS 교육 강사','50415944','training-purple-v1','1024x1024'),
    ('QA Engineer','50387087','development-red-v1','1536x1024'),
])
def test_recruitment_uses_selected_source_layout_and_cover_shape(client,monkeypatch,role,reference,layout,image_size):
    monkeypatch.setenv('KLINK_RECRUITMENT_IMAGES','1')
    monkeypatch.setattr(hr_recruitment_autofill,'generate',lambda role: {'duties':'직무 업무 초안'})
    owner=client('hr.a')
    start=owner.post(RECRUITMENT,json={'prompt':'채용공고 작성해줘','request_id':str(uuid4())}).raise_for_status().json()
    draft=owner.post(RECRUITMENT,json={'prompt':role,'notice_id':start['id'],'revision':start['revision']}
        ).raise_for_status().json()
    assert draft['design']['reference']['id']==reference
    assert draft['design']['reference']['source_layout']==layout
    job=hr_recruitment.claim_image()
    assert job['title']==role+' 채용' and job['size']==image_size
    updated=owner.put(RECRUITMENT+'/'+draft['id'],json={'values':{**draft['values'],'workdays':'월~금',
        'transport':'셔틀 운행','interview_notice':'면접 장소는 개별 안내'},'revision':draft['revision']}
        ).raise_for_status().json()
    assert updated['design']==draft['design'] and updated['values']['workdays']=='월~금'
    assert updated['values']['transport']=='셔틀 운행' and updated['values']['interview_notice']=='면접 장소는 개별 안내'


def test_recruitment_jobkorea_text_template_keeps_selected_source_and_approved_snapshot(
        client,recruitment_operator,monkeypatch):
    monkeypatch.setenv('KLINK_RECRUITMENT_IMAGES','1')
    monkeypatch.setattr(hr_recruitment_autofill,'generate',lambda role: {
        'duties':role+' 직무 교육', 'requirements':'교육 운영 경험',
    })
    owner,guest=client('hr.a'),client('guest')
    recruit_login(recruitment_operator)
    start=owner.post(RECRUITMENT,json={'prompt':'잡코리아 공고 작성해줘','request_id':str(uuid4())}
        ).raise_for_status().json()
    draft=owner.post(RECRUITMENT,json={'prompt':'CS 교육 강사','notice_id':start['id'],'revision':start['revision']}
        ).raise_for_status().json()
    assert draft['design']==start['design']
    assert draft['design']['jobkorea_template'] and draft['design']['reference_locked']
    assert draft['design']['reference']['id']=='50387087'
    assert draft['image'] is None and draft['artwork_state']=='none' and hr_recruitment.claim_image() is None
    path=RECRUITMENT+'/'+draft['id']
    assert owner.post(path+'/image',json={'revision':draft['revision']}).status_code==422
    approved_values={
        **draft['values'],**draft['role_proposals'],'department':'교육팀','employment':'시연용 정규직',
        'start':'2026-12-01','end':'2026-12-14','apply':'온라인 접수',
    }
    saved=owner.put(path,json={'values':approved_values,'revision':draft['revision'],'reference_id':'50415944'}
        ).raise_for_status().json()
    assert saved['design']==draft['design']
    pending=owner.put(path,json={'values':approved_values,'revision':saved['revision'],'request_review':True}
        ).raise_for_status().json()
    approved=recruit_decision(recruitment_operator,pending,publish_to_site=False).raise_for_status().json()
    assert pending['status']=='pending_review' and approved['status']=='approved'
    assert approved['design']==start['design'] and approved['values']==approved_values
    assert approved['image'] is None and guest.get(CAREERS+'/'+draft['id']).status_code==404


@pytest.mark.parametrize(('prompt','expected'), [
    ('AI 엔지니어',{'role':'AI 엔지니어'}),
    ('직무명: 데이터 분석가\n부서: 분석팀\n고용 형태: 정규직\n담당 업무: 데이터 품질 점검\n'
     '근무지: 서울\n급여: 연봉 5000만원\n접수 기간: 2026-12-07 ~ 2026-12-18\n지원 방법: 온라인 접수',
     {'role':'데이터 분석가','department':'분석팀','employment':'정규직','duties':'데이터 품질 점검',
      'location':'서울','pay':'연봉 5000만원','start':'2026-12-07','end':'2026-12-18','apply':'온라인 접수'}),
    ('데이터 분석가 2명을 정규직으로 채용합니다. 서울에서 근무합니다.',
     {'role':'데이터 분석가','employment':'정규직','headcount':'2','location':'서울'}),
    ('데이터 분석가, 근무지 서울',{'role':'데이터 분석가','location':'서울'}),
])
def test_recruitment_jobkorea_accepts_title_or_brief_directly(client,monkeypatch,prompt,expected):
    monkeypatch.setenv('KLINK_RECRUITMENT_IMAGES','1')
    monkeypatch.setattr(hr_recruitment.brief,'extract',lambda text,labels,missing: {'location':'서울'}
                        if '서울에서 근무합니다' in text or '근무지 서울' in text else {})
    monkeypatch.setattr(hr_recruitment_autofill,'generate',
                        lambda role: {'duties':role+' 업무 초안','requirements':'관련 도구 활용 역량','pay':'이전 공고 급여'})
    owner=client('hr.a')
    draft=owner.post(RECRUITMENT,json={'prompt':prompt,'template':'jobkorea','request_id':str(uuid4())}
        ).raise_for_status().json()
    assert draft['values']==expected
    assert draft['role_proposals']['requirements']=='관련 도구 활용 역량'
    assert 'pay' not in draft['role_proposals']
    assert ('duties' in draft['role_proposals']) == ('duties' not in expected)
    assert draft['design']['jobkorea_template'] and draft['design']['reference']['id']=='50387087'
    assert draft['status']=='draft' and draft['approval'] is None and not draft['auto_review']
    assert draft['image'] is None and hr_recruitment.claim_image() is None


def test_recruitment_writing_questions_leave_the_draft_tool_unselected():
    assert hr_work_catalog.choose('채용공고 초안 작성해줘') == 'job_post'
    assert hr_work_catalog.choose('채용공고 작성은 어떻게 하나요?') is None
    assert hr_work_catalog.choose('채용공고 작성 규정 알려줘') is None


def test_custom_recruitment_fills_reference_brief_then_reuses_owner_draft(client,recruitment_operator,monkeypatch):
    owner, other = client('hr.a'), client('hr.b')
    archive_before = owner.get(RECRUITMENT+'/archive').raise_for_status().json()['items']
    def unexpected_model(*args):
        pytest.fail('The source-bound recruitment parser should not call the LLM')
    monkeypatch.setattr(hr_recruitment.brief,'extract',unexpected_model)
    monkeypatch.setattr(hr_recruitment_autofill,'generate',unexpected_model)
    first = '대전에서 AI 엔지니어 2명 채용할 거야. 정규직이고 연봉 4000만원이야. 채용공고 만들어줘.'
    second = ('기업명은 KTcs이고, 사내 AI 서비스 개발 업무야. Python 필수, 주 5일 9시부터 6시까지. '
              '2030년 12월 15일까지 홈페이지 접수. 서류, 면접, 합격 순서로 해줘.')
    draft = owner.post(RECRUITMENT,json={'prompt':first,'template':'jobkorea_custom','request_id':str(uuid4())}
                       ).raise_for_status().json()
    assert draft['values']=={'location':'대전','role':'AI 엔지니어','headcount':'2','pay':'연봉 4000만원',
                             'employment':'정규직','title':'AI 엔지니어 채용'}
    assert draft['design']['custom_recruitment'] and '기업명' in draft['missing'] and '접수 마감일' in draft['missing']
    assert draft['approval'] is None and draft['status']=='draft'
    body = {'prompt':second,'notice_id':draft['id'],'revision':draft['revision']}
    assert other.post(RECRUITMENT,json=body).status_code==403
    filled = owner.post(RECRUITMENT,json=body).raise_for_status().json()
    assert filled['id']==draft['id'] and filled['revision']==draft['revision']+1
    assert owner.post(RECRUITMENT,json=body).status_code==409
    assert not filled['missing'] and not filled['issues'] and 'unmapped' not in filled['values']
    assert filled['values']['company']=='KTcs' and filled['values']['requirements']=='Python 필수'
    assert filled['values']['end']=='2030-12-15' and 'start' not in filled['values']
    assert filled['phase']=='접수 마감일 확정'
    assert filled['values']['steps']=='서류 → 면접 → 합격' and filled['approval'] is None
    assert {item['id'] for item in owner.get(RECRUITMENT+'/archive').json()['items']}=={draft['id'],*(item['id'] for item in archive_before)}
    assert other.get(RECRUITMENT+'/archive').status_code==403
    path = RECRUITMENT+'/'+draft['id']
    pending = owner.put(path,json={'values':filled['values'],'revision':filled['revision'],'request_review':True}).raise_for_status().json()
    assert pending['status']=='pending_review'
    assert owner.put(path,json={'values':filled['values'],'revision':pending['revision']}).status_code==409
    recruit_login(recruitment_operator)
    approved = recruit_decision(recruitment_operator,pending,publish_to_site=False).raise_for_status().json()
    assert approved['status']=='approved' and approved['values']==filled['values']
    assert client('guest').get(CAREERS+'/'+draft['id']).status_code==404
    revised = owner.put(path,json={'values':{**approved['values'],'pay':'연봉 4500만원'},'revision':approved['revision']}
                        ).raise_for_status().json()
    assert revised['status']=='draft' and revised['approval'] is None and revised['review_history'][0]['state']=='approved'
    assert recruit_decision(recruitment_operator,pending,publish_to_site=False).status_code==404
    resubmission = owner.put(path,json={'values':revised['values'],'revision':revised['revision'],'request_review':True}
                             ).raise_for_status().json()
    assert resubmission['status']=='pending_review'
    assert recruit_decision(recruitment_operator,pending,publish_to_site=False).status_code==409
    guest = client('guest')
    public_detail = CAREERS+'/'+draft['id']
    assert guest.get(public_detail).status_code==404
    assert all(item['id']!=draft['id'] for item in guest.get(CAREERS).raise_for_status().json()['items'])
    published = recruit_decision(recruitment_operator,resubmission,publish_to_site=True).raise_for_status().json()
    assert published['status']=='published' and published['url']=='/careers/'+draft['id']
    assert published['approval']['revision']==resubmission['revision']
    assert owner.get(path).raise_for_status().json()['url']==published['url']
    detail = guest.get(public_detail).raise_for_status().json()
    assert detail['values']==revised['values'] and detail['design']==resubmission['design']
    retry = recruit_decision(recruitment_operator,resubmission,publish_to_site=True).raise_for_status().json()
    assert retry['published_at']==published['published_at'] and retry['approval']==published['approval']
    public_items = guest.get(CAREERS).raise_for_status().json()['items']
    assert [item['url'] for item in public_items if item['id']==draft['id']]==[published['url']]


def test_custom_recruitment_requires_a_separate_draft_per_role(client):
    owner = client('hr.a')
    for brief in ('직무 1: AI 엔지니어\n직무 2: 서비스 QA', '직무: AI 엔지니어\n모집 분야: 서비스 QA',
                  'AI 엔지니어 2명과 서비스 QA 1명 채용해줘', 'AI 엔지니어 2명 모집, 서비스 QA 1명 채용'):
        rejected = owner.post(RECRUITMENT,json={'template':'jobkorea_custom','prompt':brief})
        assert rejected.status_code==422 and '직무 하나' in rejected.json()['detail']

    first = owner.post(RECRUITMENT,json={'template':'jobkorea_custom','prompt':'AI 엔지니어 2명 채용'}).raise_for_status().json()
    path = RECRUITMENT+'/'+first['id']
    for brief in ('직무 2: 서비스 QA', '직무: 서비스 QA', '서비스 QA 1명 채용', '다른 직무도 계약직'):
        rejected = owner.post(RECRUITMENT,json={'notice_id':first['id'],'revision':first['revision'],'prompt':brief})
        assert rejected.status_code==422 and '새 공고' in rejected.json()['detail']
    rejected_form = owner.put(path,json={'revision':first['revision'],'values':{**first['values'],'job_2_role':'서비스 QA'}})
    assert rejected_form.status_code==422
    assert owner.get(path).raise_for_status().json()==first

    second = owner.post(RECRUITMENT,json={'template':'jobkorea_custom','prompt':'직무: 서비스 QA\n인원: 1명'}).raise_for_status().json()
    assert first['id']!=second['id'] and first['values']['role']=='AI 엔지니어'
    assert second['values']['role']=='서비스 QA' and second['values']['headcount']=='1'
    assert not any(key.startswith('job_') for key in second['values'])
    renamed = owner.post(RECRUITMENT,json={'notice_id':first['id'],'revision':first['revision'],
                         'prompt':'공고 내용 수정: 직무: 선임 AI 엔지니어'}).raise_for_status().json()
    assert renamed['id']==first['id'] and renamed['values']['role']=='선임 AI 엔지니어'
    assert renamed['values']['headcount']=='2'


def test_custom_recruitment_fills_job_title_and_notes_from_separate_lines(client):
    owner = client('hr.a')
    prompt = ('FDE engineer\n담당 업무는 고객 요구사항을 파악하고 현장에 AI 솔루션을 구축하는 일입니다. '
              '지원 자격은 Python과 API 연동 경험입니다. 서울에서 근무합니다. 정규직이고 연봉 6000만원이에요.')
    draft = owner.post(RECRUITMENT,json={'template':'jobkorea_custom','prompt':prompt}).raise_for_status().json()
    assert draft['values']==dict(role='FDE engineer',title='FDE engineer 채용',
        duties='고객 요구사항을 파악하고 현장에 AI 솔루션을 구축하는 일',requirements='Python과 API 연동 경험',
        location='서울',employment='정규직',pay='연봉 6000만원')
    assert '기업명' in draft['missing'] and '지원 방법' in draft['missing']

    placeholder = owner.post(RECRUITMENT,json={'template':'jobkorea_custom','prompt':'FDE engineer\nsodyd tjtnf .....'}
                              ).raise_for_status().json()
    assert placeholder['values']['role']=='FDE engineer' and 'duties' not in placeholder['values']
    assert 'sodyd tjtnf' in placeholder['values']['unmapped']

    facts = owner.post(RECRUITMENT,json={'template':'jobkorea_custom','prompt':'서울에서 근무합니다.\n연봉 6000만원'}
                       ).raise_for_status().json()
    assert facts['values']==dict(location='서울',pay='연봉 6000만원')


def test_custom_recruitment_preserves_a_legacy_multi_role_draft(client,recruitment_operator):
    owner = client('hr.a')
    draft = owner.post(RECRUITMENT,json={'template':'jobkorea_custom','prompt':'''기업명: KTcs
접수 마감일: 2030-12-15
접수 방법: 홈페이지 접수
전형 절차: 서류 → 면접
직무 1: 데이터 엔지니어
인원: 2명
담당 업무: 데이터 파이프라인 운영
지원 자격: SQL 활용
고용 형태: 정규직
급여: 연봉 4200만원
근무시간: 09:00~18:00
근무지: 대전
공고 배치 검토 후 담당자 문의'''}).raise_for_status().json()
    # Records saved before the one-role workflow still need to round-trip through review.
    with hr_work_store.connection(write=True) as conn:
        row = conn.execute('SELECT theme,design FROM hr_recruitment_notice WHERE id=?',(draft['id'],)).fetchone()
        legacy = {**draft['values'],'title':'데이터 엔지니어 · 서비스 QA 채용','job_2_role':'서비스 QA',
                  'job_2_headcount':'1','job_2_duties':'테스트 케이스 작성','job_2_requirements':'테스트 자동화 경험',
                  'job_2_employment':'계약직','job_2_pay':'연봉 3800만원','job_2_hours':'10:00~19:00','job_2_location':'서울'}
        digest = hr_recruitment.notice_digest(row['theme'],legacy,row['design'])
        conn.execute('UPDATE hr_recruitment_notice SET fields=?,digest=? WHERE id=?',
                     (hr_work_store.encode(legacy),digest,draft['id']))
    draft = owner.get(RECRUITMENT+'/'+draft['id']).raise_for_status().json()
    assert draft['title']=='데이터 엔지니어 · 서비스 QA 채용' and not draft['missing']
    assert draft['values']['job_2_pay']=='연봉 3800만원' and draft['values']['job_2_role']=='서비스 QA'
    assert draft['values']['unmapped']=='공고 배치 검토 후 담당자 문의'
    payload = {'notice_id':draft['id'],'revision':draft['revision']}
    assert owner.post(RECRUITMENT,json={**payload,'prompt':'직무 4: 지원'}).status_code==422
    updated = owner.post(RECRUITMENT,json={**payload,'prompt':'직무 1:\n연봉: 4300만원'}).raise_for_status().json()
    assert updated['values']['pay']=='연봉 4300만원' and updated['values']['job_2_pay']==draft['values']['job_2_pay']
    pending = owner.post(RECRUITMENT,json={'notice_id':draft['id'],'revision':updated['revision'],
                         'prompt':'담당자 검토 요청해줘'}).raise_for_status().json()
    assert pending['status']=='pending_review' and pending['values']==updated['values']
    recruit_login(recruitment_operator)
    assert recruit_decision(recruitment_operator,pending,publish_to_site=False).status_code==422
    returned = recruit_decision(recruitment_operator,pending,'returned','지원 문구를 확인해 주세요.').raise_for_status().json()
    assert returned['status']=='returned' and returned['values']['job_2_role']=='서비스 QA'


def test_custom_recruitment_imports_html_and_pins_template_version(client,recruitment_operator):
    operator = recruitment_operator
    owner = client('hr.a')
    markup = ('<main style="color:#a30318;font-family:Malgun Gothic"><h1>기존 공고 제목</h1>'
              '<p>{{companyName}} {{period}} {{method}} {{steps}}</p>{{#jobs}}'
              '<table><tr><th>{{role}}</th><td>{{count}} {{duties}} {{requirements}} '
              '{{employment}} {{salary}} {{hours}} {{location}}</td></tr></table>{{/jobs}}</main>')
    registration = {'code':'ktcs-test','name':'채용 검증 서식','html':markup,'mapping':{'title':'기존 공고 제목'}}
    assert operator.post(RECRUITMENT_TEMPLATES,json=registration).status_code==401
    assert operator.post('/api/control/session/demo',json={'role':'data_admin'}).status_code==403
    recruit_login(operator)
    assert operator.post(RECRUITMENT_TEMPLATES,json={**registration,'html':markup+'<form></form>'}).status_code==422
    one = operator.post(RECRUITMENT_TEMPLATES,json=registration).raise_for_status().json()
    assert one['version']==1
    assert operator.post(RECRUITMENT_TEMPLATES,json=registration).raise_for_status().json()['version']==1
    assert owner.get(RECRUITMENT+'/templates').json()['items']==[{'code':one['code'],'version':1,'name':one['name']}]
    first = owner.post(RECRUITMENT,json={'template':'jobkorea_custom','prompt':('공고 서식: ktcs-test\n'
        '직무: 플랫폼 엔지니어\n인원: 2명\n담당 업무: 자료 <노드> 검토')}).raise_for_status().json()
    assert first['template_html'].count('<table>')==1 and '2명' in first['template_html']
    assert '#a30318' in first['template_html'] and '자료 &lt;노드&gt; 검토' in first['template_html']
    assert '기존 공고 제목' not in first['template_html'] and '{{' not in first['template_html']
    second = operator.post(RECRUITMENT_TEMPLATES,json={**registration,'html':markup.replace('#a30318','#202a44')}
                           ).raise_for_status().json()
    assert second['version']==2
    path = RECRUITMENT+'/'+first['id']
    assert owner.get(path).json()['design']['custom_template']['version']==1
    update = owner.post(RECRUITMENT,json={'notice_id':first['id'],'revision':first['revision'],'prompt':'공고 서식: ktcs-test@2'}
                        ).raise_for_status().json()
    assert update['revision']==first['revision']+1 and update['values']==first['values']
    assert '#202a44' in update['template_html'] and '플랫폼 엔지니어' in update['template_html']


def test_recruitment_jobkorea_template_saves_pasted_form_as_draft(client):
    owner = client('hr.a')
    prompt = ('''직무명: 데이터 분석가
부서: 분석팀
공고 소개: 데이터의 품질을 함께 높일 동료를 찾습니다.
고용 형태: 정규직
담당 업무: 데이터 품질 점검
지원 자격: SQL 활용 능력
우대 조건: 데이터 모델링 경험
접수 기간: 2026-12-07 ~ 2026-12-18
지원 방법: 온라인 접수
전형 절차: 서류 검토 후 면접
제출 서류: 이력서
담당자 승인 요청해줘''')
    draft = owner.post(RECRUITMENT,json={'prompt':prompt,'template':'jobkorea','request_id':str(uuid4())}
        ).raise_for_status().json()
    assert not draft['missing'] and not draft.get('role_proposals') and draft['can_request_review']
    assert draft['status'] == 'draft' and not draft['auto_review'] and draft['approval'] is None


def test_recruitment_attachments_publish_only_after_approval(client,recruitment_operator):
    owner,other,guest=client('hr.a'),client('hr.b'),client('guest')
    recruit_login(recruitment_operator)
    hold = JOB_DETAILS.replace('데이터 분석가','시연 콘텐츠 큐레이터')+'\n초안만 작성해줘.'
    draft=owner.post(RECRUITMENT,json={'prompt':hold,'request_id':str(uuid4())}).raise_for_status().json()
    saved_values={**draft['values'],'benefits':'시연 복지 안내'}
    edit={'notice_id':draft['id'],'revision':draft['revision'],'values':saved_values,'request_review':True}
    path=RECRUITMENT+'/edit-media'
    with BytesIO() as buffer:
        Image.new('RGB',(32,20),'teal').save(buffer,format='PNG')
        upload=buffer.getvalue()
    files={'benefits':('benefits.png',upload,'image/png'),'cover':('cover.png',upload,'image/png')}
    assert other.post(path,data={'edit':json.dumps(edit)},files=files).status_code==403
    assert owner.post(path,data={'edit':json.dumps(edit)},files={'benefits':('fake.png',b'bad image','image/png')}).status_code==422
    saved=owner.post(path,data={'edit':json.dumps(edit)},files=files).raise_for_status().json()
    assert saved['values']==saved_values and saved['status']=='pending_review'
    assert saved['image'] and saved['benefits_image']
    approved_preview=recruitment_operator.get(RECRUITMENT_REVIEW+'/'+draft['id']).raise_for_status().json()
    assert other.get(saved['benefits_image']['url']).status_code==403
    assert guest.get(CAREERS+'/'+draft['id']).status_code==404
    result=recruit_decision(recruitment_operator,approved_preview).raise_for_status().json()
    assert result['status']=='published'
    for slot in ('image','benefits_image'):
        private_url=approved_preview[slot]['url']
        public_url=result[slot]['url']
        assert private_url.rsplit('/',1)[-1]==public_url.rsplit('/',1)[-1]
        response=guest.get(public_url).raise_for_status()
        assert response.headers['Content-Type']=='image/webp'
        assert response.content==owner.get(saved[slot]['url']).raise_for_status().content


def test_recruitment_saved_introduction_survives_removal_of_separate_writer(client,recruitment_operator):
    owner=client('hr.a')
    recruit_login(recruitment_operator)
    draft=owner.post(RECRUITMENT,json={'prompt':JOB_DETAILS+'\n초안만 작성해줘.',
        'request_id':str(uuid4())}).raise_for_status().json()
    assert 'introduction' not in {field['key'] for field in draft['fields']}
    introduction='데이터 분석가를 모집합니다. 관심 있는 분들의 지원을 바랍니다.'
    with hr_work_store.connection(write=True) as conn:
        conn.execute("ALTER TABLE hr_recruitment_notice ADD COLUMN authoring TEXT NOT NULL DEFAULT ''")
        conn.execute('UPDATE hr_recruitment_notice SET authoring=? WHERE id=?',('{"previous_writer":true}',draft['id']))
    saved=owner.put(RECRUITMENT+'/'+draft['id'],json={'revision':draft['revision'],
        'values':{**draft['values'],'introduction':introduction},'request_review':True}).raise_for_status().json()
    assert saved['status']=='pending_review' and 'authoring' not in saved
    assert 'introduction' in {field['key'] for field in saved['fields']}
    approved=recruit_decision(recruitment_operator,saved,publish_to_site=False).raise_for_status().json()
    assert approved['status']=='approved' and approved['values']['introduction']==introduction


def test_nonannual_leave_proof_checks_type_period_and_owner(client):
    browser,other=client('hr.a'),client('hr.b')
    values=dict(leave_kind='병가',start='2026-12-01',end='2026-12-09',reason='시연 증빙 검증')
    assert not save(browser,ask(browser,'병가 신청서 작성해줘')['result']['draft'],values)['submittable']
    evidence=browser.post(WORK+'/attachment',data={'purpose':'leave'},
        files={'file':('proof.txt','진단서\n시작일: 2026-12-01\n종료일: 2026-12-09'.encode(),'text/plain')})
    assert evidence.status_code==200,evidence.text
    proof=evidence.json()
    assert not proof['excerpt']
    values['evidence']=next(f['value'] for f in proof['draft']['fields'] if f['key']=='evidence')
    other_draft=ask(other,'병가 신청서 작성해줘')['result']['draft']
    assert not save(other,other_draft,values)['submittable']
    assert not save(browser,ask(browser,'병가 신청서 작성해줘')['result']['draft'],dict(values,end='2026-12-10'))['submittable']
    preview=save(browser,proof['draft'],values)
    assert preview['submittable']
    submitted=confirm(browser,preview['item']).json()
    assert hr_work_store.review(submitted['id'],submitted['revision'],'approved')['status']=='approved'


def test_public_form_export_keeps_fields_and_ownership(client):
    from pypdf import PdfReader

    owner, other = client('hr.a'), client('hr.b')
    draft = owner.get(WORK+'/templates/leave_of_absence').json()
    assert draft['public_form']['kind']=='adapted'
    assert draft['fields'][0]['section']=='휴직 종류·기간'
    values = dict(leave_kind='개인휴직', start='2026-12-14', end='2026-12-16', reason='시연 신청 사유')
    item = save(owner, draft, values)['item']
    assert item['public_form_pdf']
    path = WORK+f'/items/{item["id"]}/download'
    assert other.get(path, params={'format':'public-pdf'}).status_code==404
    doc = owner.get(path).raise_for_status()
    default = PdfReader(BytesIO(doc.content))
    assert doc.headers['content-type'] == 'application/pdf'
    assert values['reason'] in default.pages[0].extract_text()
    pdf = owner.get(path, params={'format':'public-pdf'}).raise_for_status()
    pages = PdfReader(BytesIO(pdf.content)).pages
    assert len(pages)==2 and int(pages[0].cropbox.width)==420
    assert values['reason'] in pages[-1].extract_text()
    assert owner.get(WORK+'/public-forms/seed_hr_forms').content.startswith(b'%PDF')
    assert owner.get(WORK+'/public-forms/unknown').status_code==404


def test_leave_pdf_fills_public_original_and_links_its_source(client):
    from pypdf import PdfReader

    owner, other = client('hr.a'), client('hr.b')
    draft = ask(owner,'연차 신청서 작성해줘')['result']['draft']
    original = 'https://www.law.go.kr/LSW/flDownload.do?bylClsCd=200203&flSeq=145269159'
    assert original in {link['href'] for link in draft['public_form']['links']}
    values = dict(leave_kind='연차',start='2026-12-14',end='2026-12-14',reason='개인 일정')
    item = save(owner,draft,values)['item']
    assert item['public_form_pdf'] and item['status']=='draft'
    path = WORK+f'/items/{item["id"]}/download'
    assert other.get(path,params={'format':'source-pdf'}).status_code==404
    pdf = owner.get(path,params={'format':'source-pdf'}).raise_for_status()
    assert pdf.headers['Cache-Control']=='no-store'
    pages = PdfReader(BytesIO(pdf.content)).pages
    assert len(pages)==2
    first = pages[0].extract_text()
    assert values['reason'] in first and values['start'] in first
    assert original in {link.get_object()['/A']['/URI'] for link in pages[-1]['/Annots']}


def test_reference_links_do_not_generate_a_fake_original(client):
    owner = client('hr.a')
    draft = owner.get(WORK+'/templates/job_post').raise_for_status().json()
    item = save(owner, draft, dict(role='인사 운영 담당자'))['item']
    assert draft['public_form']['links'] and item['download_kind'] == 'original'
    path = WORK+f'/items/{item["id"]}/download'
    published = owner.get(draft['public_form']['original']['href']).raise_for_status()
    assert owner.get(path).raise_for_status().content == published.content
    for fmt in ('public-pdf', 'source-pdf'):
        assert owner.get(path, params={'format': fmt}).status_code == 404


def test_attendance_original_and_one_off_hwp_meeting_download(client):
    from hwpkit import decompress, extract_text, file_header_compressed, parse, section0_sid
    from hwpkit.cfb import load
    from pypdf import PdfReader

    owner, other = client('hr.a'), client('hr.b')
    employee = owner.get(WORK+'/templates/attendance_fix').raise_for_status().json()
    filled = save(owner, employee, dict(day='2026-11-16', check_out='18:03', reason='퇴근 누락 검토'))['item']
    pdf = owner.get(filled['download_path']).raise_for_status()
    front = PdfReader(BytesIO(pdf.content)).pages[0].extract_text()
    assert '18:03' in front and '퇴근 누락 검토' in front and '정정 신청서' in front
    assert other.get(filled['download_path']).status_code == 404

    for kind in ('minutes', 'meeting_report'):
        draft = owner.get(WORK+'/templates/'+kind).raise_for_status().json()
        item = save(owner, draft, dict(subject='공개 서식 기입 검토', day='2026-11-26',
                    transcript='서식 항목을 검토했습니다.'))['item']
        answer = owner.get(item['download_path']).raise_for_status()
        entries = load(BytesIO(answer.content))
        section = entries[section0_sid(entries)].data
        text = extract_text(parse(decompress(section) if file_header_compressed(entries) else section))
        assert '공개 서식 기입 검토' in text and '서식 항목을 검토했습니다.' in text
        assert other.get(item['download_path']).status_code == 404


def assert_assigned_notice_review(response):
    assert (response['action'], response['tool']) == ('recruitment_review', 'recruitment_review')
    catalog = response['result']
    assert catalog['access_scope'] == 'assigned_recruitment_only' and 'draft' not in catalog
    assert isinstance(catalog['applications'], list) and catalog['held_notice_versions'] >= 0
    assert all(row['source']=='approved_notice_snapshot' and len(row['criteria_sha256'])==64 for row in catalog['criteria'])


def test_registered_form_titles_choose_employee_or_approval_workflows():
    from operations import business_catalog
    from server import hr_form_fill

    employees = {'employee:'+key: item.title for key,item in hr_work_catalog.FORMS.items()}
    approvals = {'approval:'+key: item['title'] for key,item in business_catalog.TEMPLATES.items()}
    catalog = {**employees,**approvals}
    for key,title in employees.items():
        form_id = key.removeprefix('employee:')
        canonical = hr_work_catalog.ALTERNATE_REPORT_FORMS.get(form_id, form_id)
        assert hr_form_fill.find_template(title+' 작성해줘',catalog)=='employee:'+canonical
        assert hr_form_fill.find_template(title+' 작성해줘',{key:title})==key
    for key,title in approvals.items():
        assert hr_form_fill.find_template(title+' 기안해줘',catalog)==key


def test_chat_form_fills_leave_and_approval_from_supplied_text(client):
    owner = client('hr.a')
    path = WORK+'/form-draft'
    leave = owner.post(path,data={'text':'12월 16일 개인 일정으로 연차 신청서 작성해줘'}).raise_for_status().json()
    assert leave['kind']=='employee' and leave['target']=='employee:leave_request'
    assert leave['fields']==dict(leave_kind='연차',start='2026-12-16',end='2026-12-16',reason='개인 일정')
    assert owner.get(WORK+'/items/'+leave['result']['draft']['id']).status_code==404
    trip = owner.post(path,data={'text':'출장신청서 작성해줘. 12월 1일부터 2일까지 부산 출장, 목적은 고객사 미팅이고 이동수단은 KTX예요.'}).raise_for_status().json()
    assert trip['kind']=='approval' and trip['template_id']=='travel'
    assert trip['fields']==dict(start='2026-12-01',end='2026-12-02',destination='부산',purpose='고객사 미팅',transfer='KTX')
    expense = owner.post(path,data={'text':'지출결의서 써줘\n지출 목적: 문서 인쇄\n품목: A4 용지 2박스 개당 5000원'}).raise_for_status().json()
    assert json.loads(expense['fields']['items'])[0]==dict(item='A4 용지',quantity='2',unit_price='5000')


def test_weekly_report_chat_opens_approval_and_fills_supplied_content(client):
    owner = client('hr.a')
    path = WORK+'/form-draft'
    plain = owner.post(path,data={'text':'주간 업무 보고서 작성해줘'}).raise_for_status().json()
    assert plain['kind']=='approval' and plain['template_id']=='weekly'
    assert plain['fields']=={}
    filled = owner.post(path,data={'text':'주간 업무 보고서 작성해줘.\n'
        '기간: 11월 16일~11월 22일\n이번 주 실적: 인사 규정 검토 완료\n다음 주 계획: 신청서 검증 예정'
    }).raise_for_status().json()
    assert filled['fields']==dict(start='2026-11-16',end='2026-11-22',
                                  performance='인사 규정 검토 완료',plan='신청서 검증 예정')
    truncated = owner.post(path,data={'text':'간 업무 보고서 작성해줘'}).raise_for_status().json()
    assert truncated['kind']=='clarification'
    ordinary = owner.post(path,data={'text':'업무 보고서 작성해줘'}).raise_for_status().json()
    assert ordinary['target']=='employee:work_report'
    assert ordinary['result']['draft']['approval_line']==[]


def test_chat_form_reads_attachment_and_preserves_known_target(client):
    owner = client('hr.a')
    path = WORK+'/form-draft'
    plain = '회의록\n회의 제목: 교육 운영 점검\n날짜: 12월 10일\n회의 내용: 교안을 보완하기로 했습니다.\n후속 업무는 자료를 공유하는 것입니다.'
    result = owner.post(path,files={'file':('회의록.txt',plain.encode(),'text/plain')}).raise_for_status().json()
    assert result['kind']=='employee' and result['target']=='employee:minutes'
    assert result['fields']['subject']=='교육 운영 점검' and result['fields']['day']=='2026-12-10'
    assert '교안을 보완하기로 했습니다.' in result['fields']['transcript']
    assert '후속 업무' in result['fields']['note']
    memo = plain.replace('회의 내용: ', '')
    result = owner.post(path,files={'file':('회의록.txt',memo.encode(),'text/plain')}).raise_for_status().json()
    assert result['fields']['day']=='2026-12-10'
    assert result['fields']['transcript'].startswith('교안을 보완하기로 했습니다.')
    supplement = owner.post(path,data={'target':'approval:travel'},
        files={'file':('내용.txt','출장지: 대전\n출장 목적: 현장 점검'.encode(),'text/plain')}).raise_for_status().json()
    assert supplement['fields']==dict(destination='대전',purpose='현장 점검')
    unclear = owner.post(path,files={'file':('메모.txt','일반 업무 메모입니다.'.encode(),'text/plain')}).raise_for_status().json()
    assert unclear['kind']=='clarification'
    assert client('guest').post(path,data={'text':'출장신청서 작성해줘'}).status_code==403


def test_word_table_autofill_preserves_columns_and_uses_chat_corrections(client):
    namespace = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    def paragraph(value):
        return f'<w:p><w:r><w:t>{value}</w:t></w:r></w:p>'

    rows = [
        ('출장 시작일', '출장 종료일'),
        ('2026-12-01', '2026-12-02'),
        ('출장지', '부산', '이동사항', 'KTX'),
        ('성명', '김시연', '출장목적', '고객사 미팅'),
        ('여비(원)', '35,000'), ('여비(원)', '40,000'),
    ]
    table = ''.join('<w:tr>'+''.join(f'<w:tc>{paragraph(value)}</w:tc>' for value in row)+'</w:tr>' for row in rows)
    buffer = BytesIO()
    with ZipFile(buffer,'w') as document:
        document.writestr('word/document.xml',
            f'<w:document xmlns:w="{namespace}"><w:body>{paragraph("출장신청서")}<w:tbl>{table}</w:tbl></w:body></w:document>')
    result = client('hr.a').post(WORK+'/form-draft',data={'text':'출장지: 대전'},
        files={'file':('출장신청서.docx',buffer.getvalue())}).raise_for_status().json()
    assert result['fields']==dict(start='2026-12-01',end='2026-12-02',destination='대전',transfer='KTX',purpose='고객사 미팅')


def test_scan_uses_word_positions_for_form_fields(client, monkeypatch):
    from server import hr_work_media
    def mocked_ocr(data, ext, *, layout):
        assert layout and ext == '.png'
        words = [
            (0,0,'출장신청서'), (0,65,'출장지'), (140,66,'서울'), (178,67,'본사'),
            (320,65,'이동사항'), (465,66,'KTX'), (0,122,'출장 시작일'), (140,122,'2026-02-31'),
            (320,122,'출장 종료일'), (465,122,'2026-12-02'),
        ]
        return hr_work_media.ocr_layout_text([
            dict(x=x,y=y,text=text,width=(30 if text in {'서울','본사'} else 90),height=22)
            for x,y,text in reversed(words)
        ])

    monkeypatch.setattr(hr_work_media,'windows_ocr',mocked_ocr)
    result = client('hr.a').post(WORK+'/form-draft',
        files={'file':('scan.png',b'fixture')}).raise_for_status().json()
    assert result['fields']==dict(destination='서울 본사',transfer='KTX',end='2026-12-02')


@pytest.mark.parametrize('unit,submittable',[('오전 반차',True),('오전 반자',False)])
def test_ocr_leave_unit_is_kept_separate_and_unknown_value_blocks_submission(client,monkeypatch,unit,submittable):
    from server import hr_work_media
    monkeypatch.setattr(hr_work_media,'windows_ocr',lambda data,ext,**kwargs:
        '연차 신청서\n시작일: 2026-12-24\n종료일: 2026-12-24\n신청 사유: 개인 일정\n사용 구분. '+unit)
    owner=client('hr.a')
    response=owner.post(WORK+'/form-draft',data={'text':'연차 신청서 작성해줘'},
        files={'file':('leave.png',b'fixture')}).raise_for_status().json()
    values=response['fields']
    assert values['leave_unit']==unit and values['reason']=='개인 일정'
    assert '잘못 읽힌 값은 수정' in response['result']['text']
    checked=save(owner,response['result']['draft'],values)
    assert checked['submittable'] is submittable,checked['issues']
    if not submittable:
        assert any('오전 또는 오후' in issue for issue in checked['issues'])


def test_lifecycle_approval_and_offboarding_completion_are_visible_after_approval(client):
    browser=client('hr.c')

    def submit(question,values):
        preview=save(browser,ask(browser,question)['result']['draft'],values)
        assert preview['submittable'],preview['issues']
        submitted=confirm(browser,preview['item'])
        assert submitted.status_code==200,submitted.text
        return submitted.json()

    leave=submit('2026-12-14부터 2026-12-16까지 개인휴직 신청서 작성해줘',
                dict(leave_kind='개인휴직',start='2026-12-14',end='2026-12-16',reason='시연'))
    assert len(ask(browser,'내 인사정보 조회해줘')['result']['tables'])==1
    hr_work_store.review(leave['id'],leave['revision'],'approved')
    assert ask(browser,'내 인사정보 조회해줘')['result']['tables'][1]['rows'][0][-1]=='—'
    returning=submit('2026-12-15 복직 신청서 작성해줘',dict(leave_kind='개인휴직',day='2026-12-15',reason='시연'))
    hr_work_store.review(returning['id'],returning['revision'],'approved')
    assert ask(browser,'내 인사정보 조회해줘')['result']['tables'][1]['rows'][0][-1]=='2026-12-15'
    assert ask(browser,'내 휴직·복직 이력 보여줘')['result']['tables'][0]['rows'][0][-2:] == ['2026-12-14','2026-12-15']
    leaving=submit('2026-12-20 사직 신청서 작성해줘',dict(day='2026-12-20',reason='시연'))
    assert hr_work_store.offboarding_tasks(leaving['id'])==[]
    hr_work_store.review(leaving['id'],leaving['revision'],'approved')
    tasks=hr_work_store.offboarding_tasks(leaving['id'])
    assert len(tasks)==3
    completed=hr_work_store.offboarding_tasks(leaving['id'],tasks[0]['task'])
    assert hr_work_store.offboarding_tasks(leaving['id'],tasks[0]['task'])==completed
    records=ask(browser,'퇴사 계정 회수와 자산 반납 상태 확인해줘')['result']['tables'][0]['rows']
    assert records[0][-1]=='시연 처리 완료'


def test_extended_benefit_checks_document_program(client, originals):
    browser=client('hr.b')
    result=ask(browser,'내가 받을 수 있는 복리후생 뭐가 있어?')['result']
    names={program['title'] for group in result['welfare_groups'] for program in group['programs']}
    assert {'대학교 학자금 대부','고등학교 학자금 지원','특수근무급식비'} <= names
    assert '안경 구입 지원' not in names
    response=browser.post(WORK+'/attachment',data={'purpose':'benefit'},files={
        'file':('proof.txt','영수증\n제도명: 안경 구입 지원'.encode(),'text/plain')})
    assert response.status_code==422
    result=ask(browser,'대학교 학자금 대부 복지 신청서 작성해줘')['result']
    assert result['synthetic'] is False
    saved=save(browser,result['draft'],dict(program='대학교 학자금 대부',reason='시연',company='시연 회사',request_details='담당자 검토 요청'))
    assert saved['submittable'] and not saved['item']['actual_submission_enabled']


@pytest.fixture(scope='module')
def demo(tmp_path_factory):
    directory=tmp_path_factory.mktemp('hr-work')
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv('KLINK_HR_DATA_MODE','LOCAL_EMPLOYEE_DEMO')
        patch.delenv('KLINK_SHARE_ORIGIN',raising=False)
        patch.setattr(hr_identity,'DIRECTORY',directory)
        hr_identity.provision()
    credentials=json.loads((directory/'demo-access.json').read_text(encoding='utf-8'))
    return directory,{row['username']:{key:row[key] for key in ('username','password')} for row in credentials}


@pytest.fixture
def client(demo,monkeypatch):
    directory,credentials=demo
    monkeypatch.setattr(hr_identity,'DIRECTORY',directory)
    monkeypatch.setenv('KLINK_HR_DATA_MODE','LOCAL_EMPLOYEE_DEMO')
    monkeypatch.setenv('KLINK_HR_DEMO_PAYROLL_READS','1')
    monkeypatch.delenv('KLINK_SHARE_ORIGIN',raising=False)
    from server import hr_live_data
    for flag in ('KLINK_HR_LIVE_561','KLINK_HR_DOMAIN_CONNECTION','KLINK_HR_REVIEW_EXPANSION','KLINK_HR_UNIFIED','KLINK_SUPABASE_HOLD'):
        monkeypatch.setenv(flag,'1')
    monkeypatch.setenv('KLINK_LOCAL_REVIEWED_UNITS',str(hr_live_data.CORPUS))
    monkeypatch.setattr(hr_employee_work,'today',lambda:date(2026,11,20))
    monkeypatch.setenv('KLINK_RECRUITMENT_IMAGES','0')
    with hr_runtime.LOCK:
        hr_runtime.WINDOWS.clear()
    app=FastAPI()
    for router in (benefits_api.router,hr_tools.router,hr_work_api.router,hr_recruitment_api.router):
        app.include_router(router)

    def sign_in(username):
        browser=TestClient(app)
        if username=='guest':
            assert browser.post('/api/benefits/session/reference').status_code==200
        else:
            assert browser.post('/api/benefits/session/personal-login',json=credentials[username]).status_code==200
        return browser
    return sign_in


def ask(browser,text):
    response=browser.post(ROUTE,json={'question':text})
    assert response.status_code==200,(text,response.status_code,response.text)
    return response.json()


def save(browser,draft,values):
    payload={key:draft[key] for key in ('id','template','binding','revision')}
    payload['values']=values
    response=browser.post(WORK+'/preview',json=payload)
    assert response.status_code==200,response.text
    return response.json()


def confirm(browser,item,action='submit'):
    return browser.post(f'{WORK}/items/{item["id"]}/{action}',json={'revision':item['revision'],'confirmed':True})


def test_dashboard_shows_only_the_signed_in_employees_balance_and_requests(client, monkeypatch):
    owner, other, guest = client('hr.a'), client('hr.b'), client('guest')
    path = WORK+'/dashboard'
    assert guest.get(path).status_code == 403
    before = owner.get(path).raise_for_status().json()
    other_before = other.get(path).raise_for_status().json()
    draft = owner.get(WORK+'/templates/leave_of_absence').raise_for_status().json()
    preview = save(owner, draft, dict(leave_kind='개인휴직', start='2026-12-14', end='2026-12-16', reason='대시보드 시험'))
    item = confirm(owner, preview['item']).raise_for_status().json()
    response = owner.get(path).raise_for_status()
    dashboard = response.json()
    assert response.headers['Cache-Control'] == 'no-store'
    assert dashboard['account_id'] == 'hr.a' and dashboard['leave']['days'] == '10'
    assert (dashboard['pending'], dashboard['returned']) == (before['pending']+1, before['returned'])
    assert dashboard['recent'][0]['id'] == item['id'] and 'values' not in dashboard['recent'][0]
    assert len(dashboard['alerts']) <= 4 and '대시보드 시험' not in response.text
    other_dashboard = other.get(path).raise_for_status().json()
    assert other_dashboard == other_before
    assert other_dashboard['account_id'] == 'hr.b' and other_dashboard['leave']['days'] == '10.5'
    assert all(row['id'] != item['id'] for row in other_dashboard['recent'])
    hr_work_store.review(item['id'], item['revision'], 'returned')
    returned = owner.get(path).raise_for_status().json()
    assert (returned['pending'], returned['returned']) == (before['pending'], before['returned']+1)
    assert any(alert['key'] == item['id'] for alert in returned['alerts'])

    def unavailable(*args, **kwargs):
        raise hr_employee_work.calculation_data.DataUnavailable('원장 미확인')

    monkeypatch.setattr(hr_employee_work.WorkContext, 'leave_balance', unavailable)
    recovered = owner.get(path).raise_for_status().json()
    assert recovered['leave'] is None and recovered['returned'] == before['returned']+1


@pytest.mark.parametrize('domain',[*hr_work_catalog.DOMAINS])
def test_employee_examples_for_each_domain(client,domain):
    browser=client('hr.a')
    examples=browser.get(WORK+'/catalog').json()
    forms = examples['templates']
    assert {form['id'] for form in forms} == hr_work_catalog.FORMS.keys() - hr_work_catalog.ALTERNATE_REPORT_FORMS.keys()
    assert len({form['title'] for form in forms}) == len(forms)
    for alternate, canonical in hr_work_catalog.ALTERNATE_REPORT_FORMS.items():
        assert hr_work_catalog.FORMS[alternate].title == hr_work_catalog.FORMS[canonical].title
        assert browser.get(WORK+'/templates/'+alternate).raise_for_status().json()['template'] == alternate
    for task,group,question,_ in hr_work_catalog.TASKS:
        if group==domain:
            result=ask(browser,question)
            if task in {'candidate_files', 'candidate_review'}:
                assert_assigned_notice_review(result)
                continue
            assert (result['action'],result['tool'])==('employee_work','work:'+task), (task,result['action'])
            assert result['result']['access_scope']==('REFERENCE' if task=='hiring_calendar' else 'SELF')


def test_staff_catalog_contains_employee_templates_and_both_calculation_examples(client):
    catalogs = [client(username).get(WORK + '/catalog').json() for username in ('hr.a', 'hr.b', 'hr.c')]
    first, *others = catalogs
    assert all({form['id'] for form in item['templates']} < {form['id'] for form in first['templates']} for item in others)
    assert [item['title'] for item in first['calculation_examples']] == ['야간근무시간 누락', '통상임금 미확인']
    assert all(not item['calculation_examples'] for item in others)


def test_chat_workspaces_require_personal_login_and_leave_procedures_to_rag(client):
    a, guest = client('hr.a'), client('guest')
    for question, action in (
        ('규정 문의를 남기고 싶어', 'inquiry_create'),
        ('내가 남긴 문의 목록을 보여줘', 'inquiry_list'),
        ('등록한 문의를 철회하고 싶어', 'inquiry_cancel'),
        ('계약서 사전검토 결과를 조회해줘', 'document_review'),
        ('내 할 일을 확인해줘', 'inbox'),
    ):
        assert ask(a, question)['result']['workspace_action'] == action
        reply = guest.post(ROUTE, json={'question': question}).raise_for_status().json()
        assert reply['action']=='clarification' and reply['requires_personal_login'] and 'result' not in reply
    assert guest.get(WORK+'/catalog').status_code == 403
    for question in ('문의 등록 절차를 알려줘', '근로계약서 사전검토 기준 알려줘'):
        assert ask(a, question)['action'] == 'rag'
    assert ask(a, '인사 업무 목록 보여줘')['result']['catalog'] == 'examples'
    assert ask(a, '업무 작성 양식 목록 보여줘')['result']['catalog'] == 'forms'


def test_all_catalog_forms_open_by_name_in_chat(client):
    a = client('hr.a')
    for key, template in hr_work_catalog.TEMPLATES.items():
        assert ask(a, f'{template.title} 작성해줘')['result']['draft']['template'] == key


def test_chat_calculation_demo_aliases_keep_original_date_and_account(client):
    a, b = client('hr.a'), client('hr.b')
    for example in a.get(WORK + '/catalog').json()['calculation_examples']:
        alias = example['title'] + ' 시연해줘'
        selection = ask(a, alias)
        expected = ask(a, example['question'])
        assert selection['action'] == 'calculation'
        assert selection['execution_question'] == example['question']
        assert selection['query'] == expected['query']
        assert b.post(ROUTE, json={'question': alias}).status_code == 404


def test_attendance_linked_flow_leaves_missing_check_time_blank(client):
    browser=client('hr.a')
    result=ask(browser,'이번 달 근무시간 확인하고 누락된 기록 있으면 정정 신청서 작성해줘')['result']
    assert '마감 실근로 합계' in result['text'] and result['chart']
    row=next(row for row in result['tables'][1]['rows'] if row[0]=='2026-11-16')
    assert row[2]=='미확인' and '퇴근 누락' in row[-1]
    assert result['draft']['template']=='attendance_fix'
    values={field['key']:field['value'] for field in result['draft']['fields']}
    assert values['day']=='2026-11-16' and not values['check_out']
    assert '시연 조건 충족' in ask(browser,'2026-11-25 연차 신청 가능 여부 확인해줘')['result']['text']
    assert '일정 충돌' in ask(browser,'2026-11-23 연차 신청 가능 여부 확인해줘')['result']['text']


def test_form_cannot_be_replayed_by_another_person(client):
    a,b,guest=client('hr.a'),client('hr.b'),client('guest')
    draft=a.get(WORK+'/templates/profile_change').json()
    other=dict(id=draft['id'],template=draft['template'],binding=draft['binding'],revision=0,values={'reason':'시연 준비'})
    assert b.post(WORK+'/preview',json=other).status_code==403
    assert guest.get(WORK+'/catalog').status_code==403
    assert a.post(ROUTE,json={'question':'hr.b 근무표 조회해줘'}).status_code==403
    denied = b.post(ROUTE,json={'question':'지원자 제출 서류 확인해줘'})
    assert denied.status_code == 403 and '채용 담당' in denied.json()['detail']
    assert 'result' not in denied.json()


def test_work_draft_preview_owner_status_retry_and_cancel(client):
    browser,other=client('hr.a'),client('hr.b')
    draft=ask(browser,'근태 정정 신청서 작성해줘')['result']['draft']
    incomplete=save(browser,draft,{'day':'2026-11-16'})
    assert not incomplete['submittable'] and '정정할 출근 또는 퇴근 시각' in incomplete['issues']
    assert confirm(browser,incomplete['item']).status_code==422
    draft['revision']=incomplete['item']['revision']
    full=save(browser,draft,{'day':'2026-11-16','check_out':'18:00','reason':'시연 퇴근 기록 정정'})
    assert full['submittable'] and full['item']['revision']==2
    content=browser.get(f"{WORK}/items/{draft['id']}/download").content
    from pypdf import PdfReader
    original = PdfReader(BytesIO(content)).pages[0].extract_text()
    assert '근태기록 정정 신청서' in original and '18:00' in original
    assert other.get(f"{WORK}/items/{draft['id']}/download").status_code==404
    submitted=confirm(browser,full['item']).json()
    assert submitted['status']=='submitted'
    assert confirm(browser,full['item']).json()['revision']==submitted['revision']
    assert confirm(other,submitted,'cancel').status_code==404
    cancelled=confirm(browser,submitted,'cancel').json()
    assert cancelled['status']=='cancelled'
    assert [event['status'] for event in cancelled['events']]==['draft','draft','submitted','cancelled']


def test_leave_submission_checks_conflicts_under_write_lock(client):
    browser=client('hr.a')
    first=browser.get(WORK+'/templates/leave_request').json()
    second=browser.get(WORK+'/templates/leave_request').json()
    values={'start':'2026-11-26','end':'2026-11-26','leave_kind':'연차','reason':'시연 휴가'}
    a=save(browser,first,values)
    b=save(browser,second,values)
    assert a['submittable'] and b['submittable']
    accepted=confirm(browser,a['item']).json()
    assert accepted['status']=='submitted'
    assert confirm(browser,b['item']).status_code==422
    assert confirm(browser,accepted,'cancel').json()['status']=='cancelled'


@pytest.mark.parametrize('question,start,end,reason',[
    ('다음 주 목요일에 개인 일정 때문에 연차 쓸게요', '2026-11-26', '2026-11-26', '개인 일정'),
    ('11월 26일부터 27일까지 연차 신청해줘. 사유는 가족 일정이야.', '2026-11-26', '2026-11-27', '가족 일정'),
    ('2026-11-30에 병원 방문으로 하루 연차 써 주세요', '2026-11-30', '2026-11-30', '병원 방문'),
])
def test_natural_leave_request_fills_a_form_without_submitting(client,question,start,end,reason):
    browser=client('hr.a')
    result=ask(browser,question)
    assert result['selection']=='code' and result['tool']=='work:leave_request'
    draft=result['result']['draft']
    assert {field['key']:field['value'] for field in draft['fields'] if field['value']}=={
        'leave_kind':'연차','start':start,'end':end,'reason':reason,
    }
    assert browser.get(f'{WORK}/items/{draft["id"]}').status_code==404


def test_natural_leave_followup_and_confirm_share_the_existing_approval_lifecycle(client):
    employee,other=client('hr.a'),client('hr.b')
    draft=ask(employee,'11월 30일 연차 내줘')['result']['draft']
    values={field['key']:field['value'] for field in draft['fields']}
    assert not values['reason']
    partial=save(employee,draft,values)
    assert not partial['submittable'] and partial['issues']==['신청 사유']
    assert confirm(employee,partial['item']).status_code==422

    payload={key:draft[key] for key in ('id','template','binding')}
    payload.update(revision=partial['item']['revision'],values=values,leave_text='사유는 개인 일정으로 바꿔줘')
    assert other.post(WORK+'/preview',json=payload).status_code==403
    preview=employee.post(WORK+'/preview',json=payload).json()
    assert preview['submittable'] and preview['item']['status']=='draft'
    assert preview['item']['values']=={**{key:value for key,value in values.items() if value},'reason':'개인 일정'}
    assert preview['item']['approval_line']
    assert employee.post(f'{WORK}/items/{draft["id"]}/submit',
                         json={'revision':preview['item']['revision'],'confirmed':False}).status_code==422
    assert confirm(other,preview['item']).status_code==404
    submitted=confirm(employee,preview['item']).json()
    assert submitted['status']=='submitted'
    assert [event['status'] for event in confirm(employee,preview['item']).json()['events']].count('submitted')==1


def test_natural_leave_does_not_guess_an_incomplete_period_or_intercept_policy_questions(client):
    employee=client('hr.a')
    for question in ('11월 26일 연차 이틀 쓰고 싶어요', '11월 26일부터 연차 신청해줘'):
        assert employee.post(ROUTE,json={'question':question}).status_code==422
    assert ask(employee,'연차는 어떻게 신청해?')['action']=='rag'
    assert ask(employee,'내 연차 몇 개 남았어?')['action']=='leave_balance'


def test_approved_leave_is_read_from_ledger_once(client):
    browser, other = client('hr.a'), client('hr.b')
    lookup = '2026년 11월 내 잔여 연차 조회해줘'
    before = ask(browser, lookup)['result']['totals']['remaining_minutes']
    other_before = ask(other, lookup)['result']['totals']['remaining_minutes']
    draft = ask(browser, '2026-11-25 연차 신청서 작성해줘')['result']['draft']
    preview = save(browser, draft, {'start':'2026-11-25','end':'2026-11-25','leave_kind':'연차','reason':'시연 연차'})
    submitted = confirm(browser, preview['item']).json()
    assert submitted['status'] == 'submitted'
    assert ask(browser, lookup)['result']['totals']['remaining_minutes'] == before

    assert hr_work_store.review(submitted['id'], submitted['revision'], 'approved')['status'] == 'approved'
    result = ask(browser, lookup)['result']
    assert result['totals']['remaining_minutes'] == before - 480
    assert any(row['source_revision'] == submitted['id'] for row in result['entries'])
    assert ask(other, lookup)['result']['totals']['remaining_minutes'] == other_before
    assert '일정 충돌' in ask(browser, '2026-11-25 연차 신청 가능 여부 확인해줘')['result']['text']
    with pytest.raises(HTTPException) as stale:
        hr_work_store.review(submitted['id'], submitted['revision'], 'approved')
    assert stale.value.status_code == 409
    assert ask(browser, lookup)['result']['totals']['remaining_minutes'] == before - 480


def test_approved_attendance_updates_personal_clock_record(client):
    browser = client('hr.a')
    lookup = '2026년 11월 16일 내 출퇴근 기록 조회해줘'
    assert '퇴근 미확인' in ask(browser, lookup)['result']['text']
    draft = ask(browser, '2026-11-16 근태 정정 신청서 작성해줘')['result']['draft']
    invalid = save(browser, draft, {'day':'2026-11-16','check_out':'08:00','reason':'시연 근태'})
    assert not invalid['submittable']
    draft['revision'] = invalid['item']['revision']
    preview = save(browser, draft, {'day':'2026-11-16','check_out':'18:00','reason':'시연 근태'})
    submitted = confirm(browser, preview['item']).json()
    assert submitted['status'] == 'submitted'
    assert '퇴근 미확인' in ask(browser, lookup)['result']['text']

    assert hr_work_store.review(submitted['id'], submitted['revision'], 'approved')['status'] == 'approved'
    result = ask(browser, lookup)['result']['text']
    assert '퇴근 11-16 18:00' in result and '8시간 00분' in result and '정정 승인 원장' in result


def test_profile_lookup_changes_only_after_the_owners_request_is_approved(client):
    browser, other = client('hr.a'), client('hr.b')
    lookup = '내 인사정보 조회해줘'
    def address(session):
        return dict(ask(session, lookup)['result']['tables'][0]['rows'])['주소']

    before = address(browser)
    other_before = address(other)
    draft = ask(browser, '주소나 연락처 변경 신청서 작성해줘')['result']['draft']
    preview = save(browser, draft, {'address':'시연시 인사로 22','reason':'시연 주소 변경'})
    submitted = confirm(browser, preview['item']).json()
    assert submitted['status'] == 'submitted'
    assert address(browser) == before

    assert hr_work_store.review(submitted['id'], submitted['revision'], 'approved')['status'] == 'approved'
    assert address(browser) == '시연시 인사로 22'
    assert address(other) == other_before


def test_certificate_issued_to_owner_and_downloads_as_pdf(client):
    import io
    from pypdf import PdfReader
    browser,other=client('hr.a'),client('hr.b')
    draft=browser.get(WORK+'/templates/income_cert').json()
    assert not save(browser,draft,{'year':'2021','purpose':'시연 확인'})['submittable']
    draft['revision']=1
    item=confirm(browser,save(browser,draft,{'year':'2025','purpose':'시연 확인'})['item']).json()
    assert item['status']=='issued'
    assert [event['status'] for event in item['events']][-3:]==['submitted','approved','issued']
    path=f"{WORK}/items/{item['id']}/download"
    assert other.get(path).status_code==404
    document=PdfReader(io.BytesIO(browser.get(path).content))
    assert '38,400,000' in document.pages[0].extract_text()


def test_attachment_masks_text_and_links_owner_bound_evidence(client):
    browser,other=client('hr.a'),client('hr.b')
    sample='근무일: 2026-11-13\n야간: 120분\n연락처: 010-0000-0000\n'.encode()
    response=browser.post(WORK+'/attachment',data={'purpose':'allowance'},files={'file':('proof.txt',sample,'text/plain')})
    assert response.status_code==200
    result=response.json()
    assert '010-0000-0000' not in result['excerpt'] and '마스킹' in result['excerpt']
    code=next(field['value'] for field in result['draft']['fields'] if field['key']=='evidence')
    values={'day':'2026-11-13','work_kind':'야간','minutes':'120','reason':'시연 신청','evidence':code}
    assert save(browser,result['draft'],values)['submittable']
    draft=other.get(WORK+'/templates/allowance_request').json()
    assert not save(other,draft,values)['submittable']


def test_report_from_transcript_extracts_only_source_lines_and_checks_audio_consent(client,monkeypatch):
    browser=client('hr.a')
    text='운영 자료를 검토했습니다.\n결정: 화요일에 다시 회의합니다.\n후속: 다음 주까지 작업 목록을 제출합니다.'
    transcript=browser.post(WORK+'/attachment',data={'purpose':'minutes'},files={'file':('meeting.txt',text.encode())})
    assert transcript.status_code==200 and transcript.json()['draft']['template']=='minutes'
    assert all(row[1] in text for row in transcript.json()['tables'][0]['rows'])
    calls=[]
    def substitute(data,ext,identity):
        calls.append(identity['username'])
        return text
    monkeypatch.setattr(hr_work_media,'transcribe',substitute)
    without=browser.post(WORK+'/attachment',data={'purpose':'minutes'},files={'file':('sample.wav',b'test')})
    with_consent=browser.post(WORK+'/attachment',data={'purpose':'minutes','consent':'yes'},files={'file':('sample.wav',b'test')})
    assert without.status_code==422 and with_consent.status_code==200 and calls==['hr.a']


def test_separate_reviewer_can_return_and_owner_can_edit_same_document(client):
    browser=client('hr.a')
    draft=browser.get(WORK+'/templates/profile_change').json()
    values={'reason':'주소 변경 시연','address':'시연로 1'}
    submitted=confirm(browser,save(browser,draft,values)['item']).json()
    assert submitted['status']=='submitted'
    state=hr_work_store.review(submitted['id'],submitted['revision'],'returned')
    assert state['status']=='returned'
    reopened=browser.get(f"{WORK}/items/{draft['id']}/draft").json()
    assert reopened['revision']==state['revision']
    updated=save(browser,reopened,dict(values,address='시연로 2'))
    assert confirm(browser,updated['item']).json()['status']=='submitted'


@pytest.mark.parametrize('feature',hr_work_catalog.catalog()['features'],ids=lambda item:item['id'])
def test_d01_feature_normal_entry_routes_and_draft_ownership(client,feature):
    owner=client('hr.a')
    response=ask(owner,feature['example'])
    if feature['execution']=='rag':
        steps=response.get('steps',[{'route':response}])
        assert all(step['route']['action']=='rag' for step in steps),feature['id']
    elif feature['execution']=='compound':
        assert response['action']=='compound' and len(response['steps'])>=2
        assert response['steps'][-1]['route']['result']['draft']['template']=='trip_report'
    elif feature['execution']=='calculation':
        assert response['action']=='calculation' and response['query']['scenario']=='complete'
    elif feature['id'] in {'HR-REC-03', 'HR-REC-05'}:
        assert_assigned_notice_review(response)
    else:
        assert response['action'] in {'employee_work','leave_balance'},feature['id']
        if feature['execution']=='draft':
            draft=response['result']['draft']
            assert owner.get(WORK+'/items/'+draft['id']).status_code==404
            assert client('hr.b').post(WORK+'/preview',json={
                'id':draft['id'],'template':draft['template'],'binding':draft['binding'],
                'revision':draft['revision'],'values':{field['key']:field['value'] for field in draft['fields']},
            }).status_code==403


def test_half_day_requests_reserve_separately_and_approval_debits_once(client):
    owner=client('hr.a')
    before=ask(owner,'내 연차 몇 개 남았어?')['result']['totals']['remaining_minutes']
    items=[]
    for segment in ('오전','오후'):
        question=f'12월 17일 {segment} 반차 신청서 작성해줘. 사유는 개인 일정'
        draft=owner.post(WORK+'/form-draft',data={'text':question}).raise_for_status().json()['result']['draft']
        values={field['key']:field['value'] for field in draft['fields']}
        assert values['leave_unit']==segment+' 반차'
        checked=save(owner,draft,values)
        assert checked['submittable'],checked['issues']
        assert owner.post(WORK+'/items/'+draft['id']+'/submit',json={
            'revision':checked['item']['revision'],'confirmed':False}).status_code==422
        submitted=confirm(owner,checked['item']).raise_for_status().json()
        assert ask(owner,'내 연차 몇 개 남았어?')['result']['totals']['remaining_minutes']==before
        items.append(submitted)
    for index,item in enumerate(items,1):
        hr_work_store.review(item['id'],item['revision'],'approved')
        expected=before-index*240
        assert ask(owner,'내 연차 몇 개 남았어?')['result']['totals']['remaining_minutes']==expected
        with pytest.raises(HTTPException):
            hr_work_store.review(item['id'],item['revision'],'approved')
        assert ask(owner,'내 연차 몇 개 남았어?')['result']['totals']['remaining_minutes']==expected


def test_onboarding_approval_registers_department_tasks_and_tracks_completion(client):
    owner=client('hr.a')
    draft=owner.post(WORK+'/form-draft',data={'text':'온보딩 체크리스트 작성해줘'}).raise_for_status().json()['result']['draft']
    values={field['key']:field['value'] for field in draft['fields']}
    assert values['department'] and values['checks']
    checked=save(owner,draft,values)
    assert checked['submittable']
    item=confirm(owner,checked['item']).raise_for_status().json()
    assert hr_work_store.offboarding_tasks(item['id'])==[]
    hr_work_store.review(item['id'],item['revision'],'approved')
    tasks=hr_work_store.offboarding_tasks(item['id'])
    assert {row['team'] for row in tasks}=={'인사 담당','총무·자산 담당','IT 권한 담당','교육 담당'}
    finished=hr_work_store.offboarding_tasks(item['id'],tasks[0]['task'])
    assert finished[0]['state']=='시연 처리 완료'
    assert finished==hr_work_store.offboarding_tasks(item['id'],tasks[0]['task'])
    alerts=owner.get(WORK+'/alerts').raise_for_status().json()['items']
    assert any(row['title']=='업무 계정·권한 발급' for row in alerts)


def test_uploaded_candidate_requirements_are_checked_against_document_claims(client):
    owner=client('hr.a')
    plain='DEMO-01\n입사지원서: 제출\n경력기술서: 제출\n경력증명서: 미제출\n관련업무: 10개월'
    for name,expected in (('지원서류 확인표','경력증명서: 미제출'),('채용 자격 검토표','공고 기준 미확인')):
        result=owner.post(WORK+'/form-draft',data={'text':name+' 작성해줘'},
            files={'file':('applicant.txt',plain.encode(),'text/plain')}).raise_for_status().json()
        assert result['fields']['candidate']=='DEMO-01'
        assert expected in result['fields']['checks']
        assert '기재 수치 미달' not in result['fields']['checks']
    quoted='공고 지원 자격: 관련 업무 경력 12개월 이상\n관련 업무 경력: 10개월'
    result=owner.post(WORK+'/form-draft',data={'text':'채용 자격 검토표 작성해줘'},
        files={'file':('terms.txt',quoted.encode(),'text/plain')}).raise_for_status().json()
    assert '기재 수치 미달' in result['fields']['checks']
    assert not result['fields'].get('candidate')


def test_source_form_cannot_claim_a_missing_or_changed_original(tmp_path,monkeypatch):
    from server import hr_public_forms as forms
    original=forms.public_form('chat','leave_request')
    assert original['asset_status']=='fillable_original'
    name=forms.CATALOG['files']['public_leave_application']['filename']
    monkeypatch.setattr(forms,'DATA',tmp_path)
    for damaged in (False,True):
        if damaged:
            (tmp_path/name).write_bytes(b'changed')
        source=forms.public_form('chat','leave_request')
        assert source['asset_status']=='unavailable'
        assert not any(link['href'].endswith('/public_leave_application') for link in source['links'])


def test_personal_queries_do_not_invent_policy_or_recreate_absent_records(client, monkeypatch, tmp_path):
    import sqlite3
    with hr_identity.connect() as existing, sqlite3.connect(tmp_path/'personal.sqlite3') as private:
        existing.backup(private)
    monkeypatch.setattr(hr_identity,'DIRECTORY',tmp_path)
    owner=client('hr.a')
    with hr_work_store.connection(write=True) as conn:
        identity=dict(conn.execute("SELECT * FROM accounts WHERE username='hr.a'").fetchone())
        conn.execute("DELETE FROM hr_work_data WHERE owner=? AND kind='profile'",(identity['id'],))
        hr_work_store.save_record(conn,identity['id'],'hiring',[{'job':'잘못된 공고','stage':'면접','date':'1900-01-01'}])
    assert hr_work_store.records(identity,'profile',default={})=={}
    hr_identity.upgrade_personal()
    assert hr_work_store.records(identity,'profile',default={})=={}
    with hr_work_store.connection() as conn:
        assert not conn.execute("SELECT 1 FROM hr_work_data WHERE owner=? AND kind='hiring'",(identity['id'],)).fetchone()
    archive=ask(owner,'채용 일정과 전형 안내해줘')['result']
    assert len(archive['tables'])==1 and archive['synthetic'] is False
    assert any('50387087' in source['path'] for source in archive['sources'])
    assert '잘못된 공고' not in str(archive)
    draft=owner.get(WORK+'/templates/job_post').raise_for_status().json()
    assert all(not f['value'] for f in draft['fields'] if f['key'] in {'department','role','start','end','requirements'})
    candidates=ask(owner,'지원자 DEMO-01 제출서류와 누락 항목 확인해줘')['result']
    assert '경력기술서' in str(candidates['tables']) and '공고 기준 미확인' in str(candidates['tables'])
    from server import hr_leave_sources, hr_evidence
    row=hr_leave_sources.article('병가')
    assert hr_leave_sources.sick_rule(row).evidence_from==7
    monkeypatch.setattr(hr_evidence, 'source', lambda _id: None)
    sick=ask(owner,'병가 신청서 작성해줘')['result']
    assert not sick['sources'] and '확인할 수 없어요' in sick['text']
    values=dict(leave_kind='병가',start='2026-12-01',end='2026-12-01',reason='신청')
    assert not save(owner,sick['draft'],values)['submittable']


def test_mobile_provider_sync_is_scoped_repeatable_and_does_not_fill_missing_times(client):
    owner=client('hr.a')
    first=ask(owner,'모바일 근태 기록 동기화해줘')['result']
    second=ask(owner,'모바일 근태 기록 동기화해줘')['result']
    assert '0건을 갱신' in second['text']
    assert any('미확인' in row for row in first['tables'][0]['rows'])
    assert ask(client('hr.b'),'모바일 근태 기록 동기화해줘')['result']['tables'][0]['rows']==[]


def test_education_plan_uses_registered_courses_and_stored_deadlines(client):
    reply=ask(client('hr.a'),'내 교육 이수 계획 만들어줘')['result']
    rows=reply['tables'][0]['rows']
    assert rows and rows[0][0]=='정보보호 기본교육' and rows[0][2]=='2026-11-30'
    assert reply['draft']['template']=='work_report'
    assert '개인정보보호 교육' not in {row[0] for row in rows}


def test_time_leave_uses_chunk_increment_and_only_debits_approved_minutes(client):
    owner=client('hr.a')
    before=ask(owner,'내 연차 몇 개 남았어?')['result']['totals']['remaining_minutes']
    draft=owner.post(WORK+'/form-draft',data={
        'text':'12월 18일 2시간 시간연차 신청서 작성해줘. 사유는 개인 일정',
    }).raise_for_status().json()['result']['draft']
    values={field['key']:field['value'] for field in draft['fields']}
    assert values['leave_minutes']=='120' and values['leave_unit']=='시간 연차'
    invalid=save(owner,draft,{**values,'leave_minutes':'45'})
    assert not invalid['submittable']
    draft['revision']=invalid['item']['revision']
    preview=save(owner,draft,values)
    assert preview['submittable'],preview['issues']
    item=confirm(owner,preview['item']).raise_for_status().json()
    hr_work_store.review(item['id'],item['revision'],'approved')
    assert ask(owner,'내 연차 몇 개 남았어?')['result']['totals']['remaining_minutes']==before-120


def test_tax_check_uses_the_requested_years_registered_data(client):
    owner=client('hr.a')
    with hr_work_store.connection(write=True) as conn:
        identity=conn.execute("SELECT id FROM accounts WHERE username='hr.a'").fetchone()
        hr_work_store.save_record(conn,identity['id'],'annual_income',[dict(year=2024,gross=30000000,withholding=1000000)])
        hr_work_store.save_record(conn,identity['id'],'tax_submissions',{'2024':[['교육비 증빙','미제출','영수증 확인']]})
    reply=ask(owner,'2024년 연말정산 제출 서류 확인해줘')['result']
    assert reply['tables'][0]['rows']==[['교육비 증빙','미제출','영수증 확인']]
    assert next(field['value'] for field in reply['draft']['fields'] if field['key']=='year')=='2024'
