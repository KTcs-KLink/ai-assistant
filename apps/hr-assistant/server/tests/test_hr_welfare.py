"""D01-07 original-source, privacy, absence of fixture fallback and workflow gates."""
from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import sqlite3

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest
from server import benefit_rules, benefits_api, hr_api, hr_employee_work, hr_evidence, hr_identity, hr_runtime
from server import hr_data_policy
from server import hr_welfare as welfare, hr_work_api, hr_work_catalog, hr_work_store as store
from scripts.retire_welfare_fixtures import retire

WORK='/api/benefits/hr/work'; ROUTE='/api/benefits/hr/assistant-route'
SOURCE=Path(__file__).resolve().parents[3]/'outputs/klink_hr_review_expansion_20261119/data/active-sources.jsonl'

@pytest.fixture
def originals(monkeypatch):
 rows=[json.loads(line) for line in SOURCE.read_text(encoding='utf-8').splitlines()]
 rows=deepcopy([r for r in rows if r['id'] in welfare.MAP['sources']])
 monkeypatch.setattr(hr_evidence,'corpus',lambda:(rows,))
 return rows

@pytest.fixture
def clients(tmp_path,monkeypatch,originals):
 monkeypatch.setenv('KLINK_HR_DATA_MODE',hr_data_policy.EMPLOYEE_MODE)
 monkeypatch.delenv('KLINK_SHARE_ORIGIN',raising=False)
 monkeypatch.setattr(hr_identity,'DIRECTORY',tmp_path)
 monkeypatch.setattr(hr_employee_work,'today',lambda:date(2026,11,24))
 hr_identity.provision();hr_runtime.WINDOWS.clear()
 accounts=json.loads((tmp_path/'demo-access.json').read_text(encoding='utf-8'))
 app=FastAPI()
 for router in (benefits_api.router,hr_api.router,hr_work_api.router, __import__('server.hr_tools',fromlist=['router']).router):app.include_router(router)
 result={}
 for name in ('hr.a','hr.b','hr.c'):
  client=TestClient(app);a=next(a for a in accounts if a['username']==name)
  assert client.post('/api/benefits/session/personal-login',json={k:a[k] for k in ('username','password')}).status_code==200
  result[name]=client
 result['anonymous']=TestClient(app)
 return result

def ask(client,text):
 r=client.post(ROUTE,json={'question':text});assert r.status_code==200,r.text
 return r.json()


@pytest.fixture
def reference_client(originals, monkeypatch):
    monkeypatch.setenv('KLINK_HR_DATA_MODE',hr_data_policy.MODE)
    def no_employee_store(*args, **kwargs):
        raise AssertionError('reference welfare attempted to access the employee store')

    monkeypatch.setattr(store, 'connection', no_employee_store)
    app = FastAPI()
    for router in (benefits_api.router, hr_api.router, hr_work_api.router):
        app.include_router(router)
    hr_data_policy.install(app)
    with TestClient(app) as client:
        response = client.post('/api/benefits/session/reference')
        assert response.json()['mode'] == 'reference'
        yield client


def test_reference_catalog_compares_only_current_request_facts(reference_client):
    route = '/api/benefits/hr/catalog'
    initial = reference_client.get(route)
    assert initial.headers['Cache-Control'] == 'no-store'
    catalog = initial.json()
    assert (catalog['benefit_group_count'], catalog['program_count']) == (8, 10)
    assert catalog['company'] == 'KEPCO' and catalog['synthetic'] is False

    comparison = reference_client.post(route, json={
        'company': 'KTCS', 'employee_kind': 'employee', 'active': True,
        'child_school': 'university', 'child_enrolled': True,
    })
    assert comparison.headers['Cache-Control'] == 'no-store'
    data = comparison.json()
    first = data['cards'][0]
    assert data['profile_source'] == 'USER_PROVIDED_REFERENCE'
    assert (first['id'], first['situation_match']) == ('kepco-university', 'self_report_matches')
    assert first['reference_match'] == 'difference' and first['status'] == 'needs_review'
    assert not data['actual_submission_enabled']
    assert reference_client.get(route).json() == catalog
    assert reference_client.post(route, json={'employee_id': 'outside-schema'}).status_code == 422


def test_reference_chat_welfare_keeps_rule_and_employee_boundaries(reference_client):
    recommendation = ask(reference_client, '내 복지혜택 추천해줘')['result']
    assert recommendation['access_scope'] == 'REFERENCE'
    assert recommendation['data_source'] == 'KEPCO_ORIGINAL' and len(recommendation['sources']) == 21
    assert 'welfare_profile' not in recommendation
    first_source = reference_client.get(recommendation['sources'][0]['path'])
    assert first_source.json()['company'] == 'KEPCO'

    preparation = ask(reference_client, '대학교 학자금 대부 복지 신청서 작성해줘')['result']
    assert preparation['access_scope'] == 'REFERENCE' and preparation['tables'][0]['rows']
    assert 'draft' not in preparation and not preparation['actual_submission_enabled']
    assert ask(reference_client, '학자금 대부 조건 알려줘')['action'] == 'rag'
    assert reference_client.post('/api/benefits/session/demo').status_code == 410
    assert reference_client.post('/api/benefits/session/personal-login', json={}).status_code == 410
    assert reference_client.get(WORK + '/welfare-profile').status_code == 423
    assert reference_client.post(WORK + '/form-draft').status_code == 423

def fields(draft):return {f['key']:f['value'] for f in draft['fields']}
def preview(client,draft,values):
 return client.post(WORK+'/preview',json={**{k:draft[k] for k in ('id','template','binding','revision')},'values':values})

def test_no_legacy_welfare_catalog_or_example_profile(clients):
 assert benefit_rules.CATALOG==[]
 assert benefit_rules.DEMO_PROFILE.hire_date is None and benefit_rules.DEMO_PROFILE.children_ages is None
 assert clients['hr.a'].post('/api/benefits/profile/example').status_code==410
 assert 'benefits' not in store.example_data({'scenario':'complete'})

@pytest.mark.parametrize(('question','task'),[
 ('내 복지혜택 추천해줘','benefits'),('대학교 학자금 대부 복지 신청서 작성해줘','benefit_request'),
 ('고등학교 학자금 지원 신청해줘','benefit_request'),('특수근무급식비 신청서 작성해줘','benefit_request'),
 ('안경 구입 지원 복지 신청서 작성해줘','benefit_request'),
 ('학자금 대부 조건 알려줘',None),('복리후생 규정 알려줘',None),('경조휴가 신청서 작성해줘',None),
 ('자격증 교육 신청서 작성해줘',None),('근무지 이전 인사발령안 작성해줘',None),
])
def test_routing_is_scoped(question,task):
 assert welfare.choose(question)==task
 if task:assert hr_work_catalog.choose(question)==task


def test_both_catalogs_use_same_originals_without_fictional_rules(clients,originals):
 a=clients['hr.a']
 first=a.get('/api/benefits/hr/catalog').json();second=a.get('/api/benefits/recommendations').json()
 assert first['synthetic'] is False and first['company']=='KEPCO'
 assert {c['id'] for c in first['cards']}=={c['id'] for c in second['cards']}
 assert len(first['cards'])==10 and first['counts']['eligible']==0
 lookup={r['id']:r for r in originals}
 for card in first['cards']:
  assert card['synthetic'] is False and not card['production_verified'] and not card['application_enabled']
  assert card['personal_data_source']=='LOCAL_EMPLOYEE_DB'
  for ref in card['sources']:
   assert ref['quote']==lookup[ref['id']]['text'] and ref['sha256']==lookup[ref['id']]['sha256']
  assert next(c for c in card['checks'] if c['id']=='active')['state']=='pass'
  assert next(c for c in card['checks'] if c['id']=='company')['state']=='unknown'
  assert not any(key in card for key in ('min_months','min_years','child_max_age'))
 title=' '.join(c['title'] for c in first['cards'])
 assert '안경' not in title and '자격시험' not in title and '장기근속' not in title
 university=next(c for c in first['cards'] if c['id']=='kepco-university')
 assert '연간 $10,000' in ' '.join(r['quote'] for r in university['sources'])
 overseas=next(c for c in first['cards'] if c['id']=='kepco-overseas-school')
 assert '65%' in ' '.join(r['quote'] for r in overseas['sources'])


def test_recommendation_uses_employee_snapshot_without_legacy_benefit_fixtures(clients,monkeypatch):
 monkeypatch.setattr(store,'records',lambda *a,**k:(_ for _ in ()).throw(AssertionError('fixture record read')))
 reply=ask(clients['hr.c'],'내 복지혜택 추천해줘')['result']
 assert reply['synthetic'] is False and reply['data_source']=='KEPCO_ORIGINAL'
 assert '정기건강진단' in reply['text'] and '한전' not in reply['text']
 assert len(reply['tables'])==1
 assert any('장기근속격려금 폐지' in source['title'] for source in reply['sources'])
 assert reply['welfare_profile']
 for question in [program['prompt'] for group in reply['welfare_groups'] for program in group['programs']]:
  response=clients['hr.c'].post(WORK+'/form-draft',data={'text':question})
  assert response.status_code==200,response.text
  assert response.json()['result']['synthetic'] is False


def test_employee_facts_and_supplements_are_owner_scoped(clients):
 a,b=clients['hr.a'],clients['hr.c']
 before=a.get(WORK+'/welfare-profile').json()['facts']
 other_before=b.get(WORK+'/welfare-profile').json()['facts']
 assert before['active'] and before['employee_kind']=='employee' and before['child_school']=='high'
 facts=dict(company='KEPCO',employee_kind='contract',active=True,child_school='university',child_enrolled=True)
 saved=a.put(WORK+'/welfare-profile',json=dict(consent=True,facts=facts))
 assert saved.status_code==200 and saved.json()['source']=='LOCAL_EMPLOYEE_DB'
 assert saved.json()['facts']['employee_kind']==before['employee_kind']
 assert b.get(WORK+'/welfare-profile').json()['facts']==other_before
 cards=a.get('/api/benefits/hr/catalog').json()['cards']
 assert cards[0]['id']=='kepco-university' and cards[0]['reference_match']=='self_report_matches'
 assert cards[0]['status']=='needs_review' and not cards[0]['personal_record_verified']
 assert a.put(WORK+'/welfare-profile',json=dict(consent=True,facts={**facts,'authoritative':True})).status_code==422
 assert a.put(WORK+'/welfare-profile',json=dict(consent=True,facts={**facts,'employee_id':'other'})).status_code==422
 assert a.put(WORK+'/welfare-profile',json=dict(consent=False,facts=facts)).status_code==200
 assert a.get(WORK+'/welfare-profile').json()['facts']==before
 assert clients['anonymous'].get(WORK+'/welfare-profile').status_code==401


def test_welfare_recommendation_after_month_rollover_uses_only_own_persisted_facts(clients, monkeypatch):
    monkeypatch.setattr(hr_employee_work, 'today', lambda: date(2026, 12, 1))
    for name, school, title, other_title in (
        ('hr.a', 'high', '고등학교 학자금 지원', '대학교 학자금 대부'),
        ('hr.b', 'university', '대학교 학자금 대부', '고등학교 학자금 지원'),
    ):
        client = clients[name]
        profile = client.get(WORK + '/welfare-profile').json()
        assert profile['source'] == 'LOCAL_EMPLOYEE_DB'
        assert set(profile['database_fields']) == {'active', 'employee_kind'}
        assert profile['facts']['active'] is True and profile['facts']['after_hours_work'] is None
        assert profile['facts']['child_school'] == school and 'child_school' in profile['demo_fields']
        reply = ask(client, '내 복지혜택 추천해줘')['result']
        assert title in reply['text'] and other_title not in reply['text']
        assert '한전' not in reply['text'] and reply['sources']
        specific = ask(client, title + ' 받을 수 있어?')['result']
        assert [row[0] for row in specific['tables'][0]['rows']] == [title]

@pytest.mark.parametrize(('key','value'),[('company','KTCS'),('child_school','high'),('child_enrolled',False)])
def test_scope_exclusions_and_education_are_not_replaced_with_age_or_tenure(clients,key,value):
 a=clients['hr.a'];facts=dict(company='KEPCO',employee_kind='employee',active=True,child_school='university',child_enrolled=True)
 facts[key]=value
 assert a.put(WORK+'/welfare-profile',json=dict(consent=True,facts=facts)).status_code==200
 card=next(c for c in a.get('/api/benefits/hr/catalog').json()['cards'] if c['id']=='kepco-university')
 assert card['reference_match']=='difference' and card['status']=='needs_review'
 assert card['situation_match']==('self_report_matches' if key=='company' else 'difference')
 assert next(c for c in card['checks'] if c['id']==key)['state']=='fail'
 assert not card['production_verified']

@pytest.mark.parametrize('field',['text','company','sha256','version','source_file_sha256'])
def test_changed_original_blocks_instead_of_falling_back(originals,field):
 originals[0][field]='changed'
 with pytest.raises(HTTPException) as error:welfare.catalog({})
 assert error.value.status_code==503


def test_source_scope_and_version_ambiguity_are_gated(originals,monkeypatch):
 monkeypatch.setattr(hr_evidence,'query_source_allowed',lambda *a:False)
 with pytest.raises(HTTPException):welfare.originals()
 monkeypatch.setattr(hr_evidence,'query_source_allowed',lambda *a:True)
 monkeypatch.setattr(hr_evidence,'ambiguous_versions',lambda *a:['ambiguous'])
 with pytest.raises(HTTPException):welfare.originals()


def test_local_welfare_review_is_owner_scoped_without_actual_submission(clients):
 a=clients['hr.a'];r=a.post(WORK+'/form-draft',data={'text':'대학교 학자금 대부 복지 신청서 작성해줘'})
 assert r.status_code==200,r.text
 result=r.json()['result'];draft=result['draft'];values=fields(draft)
 assert values['program']=='대학교 학자금 대부'
 assert all(not v for k,v in values.items() if k!='program')
 assert result['synthetic'] is False and draft['approval_line']==['복리후생 담당'] and draft['public_form'] is None
 saved=preview(a,draft,{**values,'reason':'검토 요청','company':'KTcs','request_details':'입력 내용'})
 assert saved.status_code==200,saved.text
 item=saved.json()['item']
 assert saved.json()['submittable'] and item['synthetic'] and not item['actual_submission_enabled']
 submitted=a.post(WORK+'/items/'+item['id']+'/submit',json={'revision':item['revision'],'confirmed':True}).raise_for_status().json()
 assert submitted['status']=='submitted'
 assert store.review(item['id'],submitted['revision'],'approved')['status']=='approved'
 assert a.get(WORK+'/items/'+item['id']).json()['status']=='approved'
 status=ask(a,'내 복지 신청 상태 알려줘')['result']
 assert any(row['id']==item['id'] and row['status']=='approved' for row in status['items'])
 assert clients['hr.c'].get(WORK+'/items/'+item['id']).status_code==404
 assert item['download_path'] is None
 assert a.get(WORK+'/items/'+item['id']+'/download').status_code==404


def test_unfounded_form_is_rejected_and_sample_evidence_is_limited_to_its_local_review(clients):
 a=clients['hr.a']
 result=ask(a,'안경 구입 지원 복지 신청서 작성해줘')['result']
 assert not result.get('draft') and '확인하지 못' in result['text']
 ui=a.post(WORK+'/form-draft',data={'text':'자격시험 지원 복지 신청서 작성해줘'}).json()
 assert ui['kind']=='clarification'
 response=a.post(WORK+'/attachment',data={'purpose':'benefit'},files={'file':('old.txt','[시연용 가상 증빙]\n영수증\n제도명: 대학교 학자금 대부'.encode(),'text/plain')})
 assert response.status_code==200,response.text
 draft=response.json()['draft']
 code=fields(draft)['evidence']
 assert code.startswith('EV-')
 other=clients['hr.c']
 other_draft=ask(other,'대학교 학자금 대부 복지 신청서 작성해줘')['result']['draft']
 invalid=preview(other,other_draft,{'program':'대학교 학자금 대부','company':'시연 회사','reason':'시연','request_details':'검토 요청','evidence':code})
 assert not invalid.json()['submittable'] and '본인 증빙' in invalid.json()['issues'][0]


def test_attached_text_is_not_promoted_to_verified_entitlement(clients):
 a=clients['hr.a']
 response=a.post(WORK+'/attachment',data={'purpose':'benefit'},files={'file':('document.txt','등록금 영수증\n제도명: 대학교 학자금 대부\n기재 항목'.encode(),'text/plain')})
 assert response.status_code==200,response.text
 reply=response.json();assert reply['synthetic'] is False and '진위' in reply['text']
 assert fields(reply['draft'])['evidence'].startswith('EV-')
 assert '미완료' in str(reply['tables'])


def test_fixture_retirement_is_scoped_and_runs_once(clients,tmp_path):
 # Fixture data here is confined to pytest's temporary database.
 with store.connection(write=True) as conn:
  owner=conn.execute('SELECT id FROM accounts LIMIT 1').fetchone()[0]
  conn.execute("INSERT INTO hr_work_item VALUES ('legacy',?,'benefit_request','{}','submitted',1,'old')",(owner,))
  conn.execute("INSERT INTO hr_work_event(item,state,at) VALUES ('legacy','submitted','old')")
  store.save_record(conn,owner,'benefits',[{'legacy':True}])
  store.save_record(conn,owner,'unrelated_domain',{'keep':True})
 result=retire(tmp_path/'personal.sqlite3',tmp_path)
 assert result['applied'] and result['deleted']['applications']==1
 with sqlite3.connect(tmp_path/'personal.sqlite3') as conn:
  assert conn.execute("SELECT body FROM hr_work_data WHERE kind='unrelated_domain'").fetchone()
 assert retire(tmp_path/'personal.sqlite3',tmp_path)['reason']=='already_retired'
 with pytest.raises(ValueError):retire(tmp_path.parent/'personal.sqlite3',tmp_path)


def test_new_welfare_has_eight_non_overlapping_groups_and_ten_variants(clients):
    data=clients['hr.a'].get('/api/benefits/hr/catalog').json()
    assert data['benefit_group_count']==8 and data['program_count']==10
    groups=data['groups']
    assert len({g['id'] for g in groups})==8
    variants=[p['id'] for g in groups for p in g['programs']]
    assert len(variants)==len(set(variants))==10
    study=next(g for g in groups if g['id']=='child-tuition')
    assert len(study['programs'])==3
    reply=ask(clients['hr.a'],'내 복지혜택 추천해줘')['result']
    assert len(reply['tables'][0]['rows'])==8 and len(reply['welfare_groups'])==8


@pytest.mark.parametrize(('program','inquiry'),[('선택적복지제도',True),('후생시설 이용',True),('업무용 피복 지급',False)])
def test_new_programs_use_originals_and_open_the_right_kind_of_blank_document(clients,program,inquiry):
    client=clients['hr.a']
    question=program+(' 복지 문의서 작성해줘' if inquiry else ' 복지 신청서 작성해줘')
    direct=ask(client,question)['result']
    response=client.post(WORK+'/form-draft',data={'text':question})
    assert response.status_code==200,response.text
    result=response.json()['result'];draft=result['draft'];values=fields(draft)
    assert values['program']==program and all(not v for k,v in values.items() if k!='program')
    assert ('문의서' in draft['title'])==inquiry
    assert direct['draft']['title']==draft['title']
    assert draft['approval_line']==['복리후생 담당'] and draft['public_form'] is None
    checked=preview(client,draft,{**values,'company':'KTcs','reason':'unit-test','request_details':'unit-test'})
    assert checked.status_code==200 and checked.json()['submittable'] and not checked.json()['item']['actual_submission_enabled']
    assert checked.json()['item']['title']==draft['title']


def test_clothing_replacement_does_not_hide_original_self_payment_exception(clients):
    card=next(c for c in clients['hr.a'].get('/api/benefits/hr/catalog').json()['cards'] if c['id']=='kepco-work-clothing')
    text=' '.join(r['quote'] for r in card['sources'])
    assert '자비' in text and '분실' in text and '훼손' in text
    assert '대여' in text and '별정직' in text and '따로 정한다' in text
    assert any(c['id']=='work_clothing_required' and c['state']=='unknown' for c in card['checks'])
    assert any('자비조제' in x for x in card['exceptions'])


def test_facilities_are_separate_from_housing_finance_and_no_point_balance_is_invented(clients):
    cards=clients['hr.a'].get('/api/benefits/hr/catalog').json()['cards']
    facility=next(c for c in cards if c['id']=='kepco-facilities')
    housing=next(c for c in cards if c['id']=='kepco-housing')
    flexible=next(c for c in cards if c['id']=='kepco-flexible')
    assert facility['group_id']!=housing['group_id'] and facility['request_mode']=='inquiry'
    assert housing['request_mode']=='application_draft' and flexible['request_mode']=='inquiry'
    assert any('배정액' in x and '미확인' in x for x in flexible['exceptions'])
    assert any('이용료' in x and '미확인' in x for x in facility['exceptions'])
    assert flexible['value']=='원문 기준 확인' and not flexible['application_enabled']
