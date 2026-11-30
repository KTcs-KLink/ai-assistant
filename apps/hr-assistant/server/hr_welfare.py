"""KEPCO welfare rules and owner-scoped conditions for local employee reviews."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict
from . import hr_data_policy, hr_evidence, hr_work_store as store

MAP = json.loads((Path(__file__).with_name('data') / 'welfare-source-map.json').read_text(encoding='utf-8'))
DEMO_FACTS = json.loads((Path(__file__).with_name('data') / 'welfare-demo-facts.json').read_text(encoding='utf-8'))
DEMO_FACTS_KIND = 'welfare_demo_facts'
APPLY = 'HF-e97a8f1095640d431b5c0dfbe9ed'
STUDENT = 'HF-02bc8bcef162af44255e66378f62'
PARENT = 'HF-f4be1f17bd21bb3d037ac57a0347'
TUITION = 'HF-2aeab07a2ebf8c2942a0b7ab4648'
OVERSEAS = 'HF-fd507571943a51004f0dc11d6004'
ABOLISHED = 'HF-c361985e06966ccc784cd1a2ded1'
FLEXIBLE = 'HF-36b7d1da5750ec77c5cd9f9be60c'
CLOTHING = 'HF-c9868bdbfb02efb48470021897de'
PROGRAMS = (
 ('kepco-high-school','고등학교 학자금 지원','학자금',r'고등\s*학교|고교',(APPLY,PARENT,TUITION,STUDENT)),
 ('kepco-university','대학교 학자금 대부','학자금',r'대학교?\b|대학교|대학\s*학자금',(APPLY,PARENT,TUITION,STUDENT)),
 ('kepco-overseas-school','해외지사 자녀 학자금','학자금',r'해외\s*지사|주재원|해외\s*자녀',(APPLY,OVERSEAS)),
 ('kepco-special-meal','특수근무급식비','급식비',r'특수\s*근무\s*급식|급식비',(APPLY,'HF-a5bc2360fe6344bbd1d9f50c0bac','HF-f74cc8b1608e0c7366db7b2e0f9d')),
 ('kepco-club','써클활동보조비','동호회',r'써클|동호회|동아리',(APPLY,'HF-c4d488d9a8cd6e8ad7645efa42e0','HF-9c37eb77c40aefa2ab4d9f395be4')),
 ('kepco-health-exam','정기건강진단','건강진단',r'건강\s*(?:진단|검진)',('HF-c7fcd7267aa7eb211dfcbf74e223',)),
 ('kepco-housing','주택자금 대부','주택자금',r'주택\s*자금|주거\s*자금',('HF-6b65144ddabfd7aaf0f3d7d7fdfe','HF-65e1f4117a670f23cc7d8b906486')),
 ('kepco-flexible','선택적복지제도','선택적복지',r'선택적\s*복지|복지\s*포인트',(FLEXIBLE,)),
 ('kepco-facilities','후생시설 이용','시설 이용',r'후생\s*시설|연수원|휴게실|오락\s*시설',('HF-6b65144ddabfd7aaf0f3d7d7fdfe','HF-465bf06362361beb654f6adff4c7')),
 ('kepco-work-clothing','업무용 피복 지급','업무 피복',r'피복|근무복|작업복|유니폼',(CLOTHING,'HF-19cb9dda947b1ee8882e13e68b1c','HF-d101232d1c5010e6bc207259cd16','HF-0ce22d1752c8ee6c43579ad0399d','HF-6ccfcdf0b73891cd6e543a675e20','HF-d2f34ffb2650f703f54e32bd619b')),
)
POLICY = re.compile(r'규정|제\s*\d+\s*조|절차|신청\s*(?:방법|조건|기준|서류)|(?:지급|지원|자격|대부)\s*(?:조건|기준|대상)|필요\s*서류')
FORM = re.compile(r'신청서|문의서|요청서|(?:신청|문의)\s*초안|신청\s*(?:해|하고\s*싶|할래)|양식.{0,8}(?:작성|만들|열어)')
UNSUPPORTED = re.compile(r'안경|자격\s*시험|자격증|장기\s*근속|경조\s*지원|근무지\s*이전')
COMMON_HOLD = '한전 자료의 현행성·회사 적용·승인 및 실제 신청 경로를 확인해야 합니다.'
FACT_LABELS = dict(company='소속 회사',employee_kind='직원 구분',active='현재 재직 여부',child_school='자녀 학교 구분',
 child_enrolled='자녀 입학·재학 여부',overseas_assignee='해외지사 주재 여부',after_hours_work='근무 종료 후·휴일 업무 여부',
 work_pattern='근무형태·담당 업무',club_participation='동호회 활동 여부',owns_home='주택 소유 여부',work_clothing_required='업무상 피복 필요 여부')

INQUIRY_TITLES={'선택적복지제도':'선택적복지 운영기준 문의서','후생시설 이용':'후생시설 이용 문의서'}

def form_title(program):
 return INQUIRY_TITLES.get(program,'업무용 피복 지급 요청 초안' if program=='업무용 피복 지급' else '복리후생 신청서')

def grouped_programs(cards):
 groups={}
 for card in cards:
  key=card['group_id']
  group=groups.setdefault(key,dict(id=key,title=card['group_title'],programs=[]))
  group['programs'].append(card)
 return list(groups.values())

def choices(cards):
 return [dict(id=g['id'],title=g['title'],programs=[dict(id=c['id'],title=c['title'],request_mode=c['request_mode'],
  action_label='문의서 작성' if c['request_mode']=='inquiry' else '신청 초안 작성',
  prompt=c['title']+(' 복지 문의서 작성해줘' if c['request_mode']=='inquiry' else ' 복지 신청서 작성해줘')) for c in g['programs']]) for g in grouped_programs(cards)]

class Facts(BaseModel):
 model_config = ConfigDict(extra='forbid',strict=True,hide_input_in_errors=True)
 company: Literal['KEPCO','KTCS','OTHER'] | None = None
 employee_kind: Literal['employee','contract','reserve_commander','security_police','fulltime_adviser','executive','other'] | None = None
 active: bool | None = None
 child_school: Literal['primary','middle','high','university','other'] | None = None
 child_enrolled: bool | None = None
 overseas_assignee: bool | None = None
 after_hours_work: bool | None = None
 work_pattern: Literal['standard_8h_40h_5d','distribution','substation_shift','other'] | None = None
 club_participation: bool | None = None
 owns_home: bool | None = None
 work_clothing_required: bool | None = None


def demo_facts(scenario):
    return Facts.model_validate(DEMO_FACTS.get(scenario, {})).model_dump(exclude_none=True)


def provision_demo_facts(conn, identity):
    facts = demo_facts(identity['scenario'])
    if facts:
        conn.execute(
            'INSERT OR IGNORE INTO hr_work_data(owner,kind,body) VALUES (?,?,?)',
            (identity['id'], DEMO_FACTS_KIND, json.dumps(facts, ensure_ascii=False)),
        )


def employee_database_facts(session, conn):
    from . import calculation_data, hr_identity
    from .hr_employee_work import today

    as_of = today()
    query = hr_identity.own_query(session, 'work', period=as_of.strftime('%Y-%m'))
    current_period = True
    try:
        try:
            raw = hr_identity.fetch(session, query, connection=conn)
        except hr_identity.PersonalPeriodMissing:
            previous_period = hr_identity.latest_own_snapshot_period(session, query.period, connection=conn)
            if previous_period is None:
                return {}
            current_period = False
            raw = hr_identity.fetch(session, hr_identity.own_query(session, 'work', period=previous_period),
                                    connection=conn)
    except calculation_data.DataUnavailable:
        return {}

    employee = raw['employees'][0]
    facts = {'active': employee['active']}
    kind = {'regular_full_time': 'employee', 'contract': 'contract'}.get(employee.get('employment_type'))
    if kind:
        facts['employee_kind'] = kind
    if current_period and any(
        row['worked_on'] <= as_of.isoformat() and row['approval_status'] == 'approved'
        and (row.get('overtime_minutes') or 0) > 0 for row in raw['attendance_records']
    ):
        facts['after_hours_work'] = True
    return facts

def profile(session,conn=None):
 identity=session.get('personal_identity')
 if session.get('mode')=='reference' or not identity or hr_data_policy.reference_only():
  return dict(facts=Facts().model_dump(),consent=False,source='NOT_CONNECTED',authoritative=False)
 if conn is None:
  with store.connection() as reader:return profile(session,reader)
 row=conn.execute("SELECT body FROM hr_work_data WHERE owner=? AND kind='welfare_profile'",(identity['id'],)).fetchone()
 record=json.loads(row['body']) if row else {}
 consent=record.get('source')=='USER_PROVIDED' and record.get('consent') is True
 provided=Facts.model_validate(record['facts']).model_dump(exclude_none=True) if consent else {}
 demo_row=conn.execute('SELECT body FROM hr_work_data WHERE owner=? AND kind=?',
                       (identity['id'],DEMO_FACTS_KIND)).fetchone()
 demo=Facts.model_validate_json(demo_row['body']).model_dump(exclude_none=True) if demo_row else {}
 stored=employee_database_facts(session,conn)
 facts=Facts.model_validate({**demo,**provided,**stored}).model_dump()
 return dict(facts=facts,consent=consent,
             source='LOCAL_EMPLOYEE_DB' if stored or demo else 'USER_PROVIDED' if provided else 'NOT_CONNECTED',
             database_fields=list(stored),demo_fields=[key for key in demo if key not in provided and key not in stored],
             authoritative=False)

def save_profile(session,facts,consent):
 from . import hr_identity
 identity=hr_identity.principal(session)
 with store.connection(write=True) as conn:
  current=profile(session,conn)
  provided=facts.model_dump(exclude=set(current['database_fields']),exclude_none=True) if consent else {}
  for key in current['demo_fields']:
   if provided.get(key)==current['facts'][key]:
    provided.pop(key,None)
  store.save_record(conn,identity['id'],'welfare_profile',dict(facts=provided,consent=consent,source='USER_PROVIDED',updated_at=datetime.now(timezone.utc).isoformat()))
 session.pop('hr',None)
 return profile(session)

def originals():
 try:
  active={r['id']:r for r in hr_evidence.corpus()[0]};selected={}
  for key,expected in MAP['sources'].items():
   row=active.get(key)
   if (not row or row.get('company')!='KEPCO' or row.get('answer_eligible') is not True or row.get('review_only') is not False
       or any(row.get(k)!=v for k,v in expected.items())
       or hashlib.sha256(row['text'].encode()).hexdigest()!=row['sha256']
       or not hr_evidence.query_source_allowed(row['title']+' '+row['section'],row)
       or hr_evidence.ambiguous_versions(row['title'],[row])):
    raise ValueError('WELFARE_ORIGINAL_IDENTITY_CHANGED')
   selected[key]=row
  return selected
 except (OSError,ValueError,KeyError) as error:
  raise HTTPException(503,'복지 원문의 허용 상태·회사·버전·해시를 확인하지 못했어요. 가상 값으로 대체하지 않습니다.') from error

def source_view(row):
 return dict(id=row['id'],company='KEPCO',title=row['title'],section=row['section'],version=row['version'],quote=row['text'],
  sha256=row['sha256'],source_file_sha256=row['source_file_sha256'],human_approved=False,ktcs_applicable=False,path='/api/benefits/hr/sources/'+row['id'])

def mentioned_programs(question):
 found=[title for _,title,_,pattern,_ in PROGRAMS if re.search(pattern,question)]
 return found or ([title for _,title,cat,_,_ in PROGRAMS if cat=='학자금'] if '학자금' in question else [])

def choose(question):
 if re.search(r'휴가|휴직|복직|연차|연가|공가',question) or POLICY.search(question):return None
 subject=bool(re.search(r'복리\s*후생|복지|학자금|급식비|동호회|써클|(?:주택|주거)\s*자금|건강\s*(?:진단|검진)|후생\s*시설|연수원|휴게실|오락\s*시설|피복|근무복|작업복|유니폼',question))
 if subject and re.search(r'(?:신청|접수|검토\s*요청|문의|결재|승인|처리).{0,22}(?:상태|현황|진행|이력|목록|결과|어디까지|됐|되었)|(?:승인|접수|처리)\s*여부',question):return 'statuses'
 if not subject and re.search(r'교육|훈련|연수|인사\s*발령',question):return None
 if FORM.search(question) and (subject or UNSUPPORTED.search(question)):return 'benefit_request'
 if subject and re.search(r'추천|받을\s*수|내가|나에게|나한테|내\s|확인|조회|보여|알려|정리|분석|뭐가?\s*있',question):return 'benefits'
 return None

def condition(key,expected,facts,ids,allowed=None):
 value=facts.get(key)
 state='unknown' if value is None or value=='other' else 'pass' if (value in allowed if allowed else value==expected) else 'fail'
 reason='입력 필요' if state=='unknown' else '개인 조건이 원문 기준에 부합' if state=='pass' else '개인 조건과 원문 기준 차이 · 담당자 확인'
 return dict(id=key,label=FACT_LABELS[key],state=state,reason=reason,source_ids=list(ids))

def condition_match(checks):
 states={check['state'] for check in checks}
 return 'difference' if 'fail' in states else 'unknown' if 'unknown' in states else 'self_report_matches'

def catalog(session,question='',as_of=None,conn=None,*,reference_facts=None):
 from .hr_employee_work import today
 if session.get('mode')=='supabase':
  from . import hr_welfare_company
  return hr_welfare_company.catalog(session, as_of).cards
 data=originals()
 if reference_facts is None:
  person=profile(session,conn)
 else:
  values=reference_facts.model_dump()
  person=dict(facts=values,source='USER_PROVIDED_REFERENCE' if any(value is not None for value in values.values()) else 'NOT_CONNECTED')
 facts=person['facts'];selected=mentioned_programs(question);cards=[]
 for key,title,category,_,ids in PROGRAMS:
  checks=[condition('active',True,facts,ids)]
  if key in {'kepco-high-school','kepco-university'}:
   checks += [condition('employee_kind',None,facts,(PARENT,),{'employee','contract','reserve_commander','security_police','fulltime_adviser'}),
    condition('child_school','high' if key.endswith('high-school') else 'university',facts,(PARENT,STUDENT)),condition('child_enrolled',True,facts,(PARENT,))]
  elif key=='kepco-overseas-school':
   checks += [condition('overseas_assignee',True,facts,(OVERSEAS,)),condition('child_school',None,facts,(OVERSEAS,),{'primary','middle','high'}),condition('child_enrolled',True,facts,(OVERSEAS,))]
  elif key=='kepco-special-meal':
   checks += [condition('after_hours_work',True,facts,ids),condition('work_pattern',None,facts,ids,{'standard_8h_40h_5d','distribution','substation_shift'})]
  elif key=='kepco-club':checks += [condition('club_participation',True,facts,ids)]
  elif key=='kepco-housing':checks += [condition('owns_home',False,facts,ids)]
  elif key=='kepco-work-clothing':checks += [condition('work_clothing_required',True,facts,(CLOTHING,))]
  situation_match=condition_match(checks)
  matches_count=sum(c['state']=='pass' for c in checks)
  checks.insert(0,condition('company','KEPCO',facts,ids))
  missing=[c['label'] for c in checks if c['state']=='unknown']
  refs=[source_view(data[rid]) for rid in ids]
  body=json.dumps([(r['id'],r['sha256'],r['version']) for r in refs],sort_keys=True)
  dependencies=['연봉 및 복리후생관리규정 시행세칙·세부 운영기준과 현행 적용 확인']
  if category=='학자금':dependencies += ['지급기준일의 재직·학교·재학 및 증빙 확인','학교 범위·지급한도·해외대학 예외·환율 기준 확인']
  if key=='kepco-overseas-school':dependencies += ['연간 한도 초과 시 사전승인과 추가 지급 예외 확인']
  if key in {'kepco-club','kepco-special-meal','kepco-housing'}:dependencies += ['별도로 정하는 지급금액·한도·서식·접수 일정 확인']
  if key=='kepco-flexible':dependencies += ['선택 가능 항목·개인 배정액·사용기한·정산 기준 미확인: 운영기준 문의만 가능','다른 제도와 중복지원·정산 가능 여부는 미확인']
  if key=='kepco-facilities':dependencies += ['실제 시설 목록·이용 대상·예약 가능일·이용료·승인 절차 미확인: 이용 문의만 가능','주택자금 대부와 별도인 시설 이용 안내이며 무료 이용·예약 확정을 뜻하지 않음']
  if key=='kepco-work-clothing':dependencies += ['업무상 필요 대상·종류·규격·수량·지급기간·지급시기 별도 기준 확인','근무 중 착용 의무·미착용 시 소속장 승인·분실/훼손 시 자비조제 조건 확인','비정규직·별정직의 지급 또는 대여 범위와 별도 적용 기준 확인']
  cards.append(dict(id=key,name=title,title=title,category=category,icon='learning' if category=='학자금' else 'home',
   group_id='child-tuition' if category=='학자금' else key,group_title='자녀 학자금' if category=='학자금' else category,
   request_mode='inquiry' if title in INQUIRY_TITLES else 'application_draft',
   description=title+' 원문 대상·기준 확인',value='원문 기준 확인',value_note='현행 회사 적용·금액 확정 전',status='needs_review',
   reference_match=condition_match(checks),situation_match=situation_match,
   reasons=['직원 시연 DB의 재직·근무 정보와 입력한 조건을 한전 원문과 대조했습니다.' if person['source']=='LOCAL_EMPLOYEE_DB' else
            '개인 정보가 연결되지 않았어요. 필요한 항목을 본인이 입력해 주세요.' if person['source']=='NOT_CONNECTED' else '본인이 제공한 조건과 한전 원문을 대조했습니다. 인사 원장 검증과 별도입니다.',COMMON_HOLD],
   checks=checks,exceptions=dependencies,checklist=[*missing,*dependencies,COMMON_HOLD],missing_information=missing,sources=refs,source=refs[0],
   policy_version=' / '.join(dict.fromkeys(r['version'] for r in refs)),policy_sha256=hashlib.sha256(body.encode()).hexdigest(),as_of=str(as_of or today()),deadline=None,
   period='원문 및 담당 부서 확인',form_id=None,synthetic=False,production_verified=False,human_approved=False,ktcs_applicable=False,application_enabled=False,policy_approval_verified=False,
   personal_data_source=person['source'],personal_record_verified=False,_priority=(title not in selected,{'self_report_matches':0,'unknown':1,'difference':2}[situation_match],-matches_count,key)))
 cards.sort(key=lambda c:c.pop('_priority'))
 return cards

def catalog_response(session,*,facts=None):
 from . import hr_runtime
 company_registry=session.get('mode')=='supabase'
 if company_registry:
  from . import hr_welfare_company
  live=hr_welfare_company.catalog(session)
  cards=live.cards
  connection_status=dict(personal_data_status=live.records_status,policy_data_status=live.policy_status,
   records_as_of=live.as_of.isoformat() if live.records_status=='found' else None)
 else:
  cards=catalog(session,reference_facts=facts)
  connection_status={}
 return dict(company='KTCS' if company_registry else 'KEPCO',synthetic=False,data_source=('COMPANY_POLICY_REGISTRY' if company_registry else 'KEPCO_ORIGINAL') if cards else 'NOT_CONNECTED',cards=cards,counts={s:sum(c['status']==s for c in cards) for s in ('eligible','needs_review','ineligible')},
  groups=choices(cards) if not company_registry else [],program_count=len(cards),benefit_group_count=len(grouped_programs(cards)) if not company_registry else 0,
  conditions_revision='' if session.get('mode')=='reference' else hr_runtime.state(session)['revision'],
  production_eligibility_verified=False,configuration_required=not bool(cards),total_verified_amount=None,actual_submission_enabled=False,
  profile_source=live.profile_source if company_registry else (cards[0]['personal_data_source'] if cards else 'NOT_CONNECTED'),
  decision_scope='approved_company_policy_and_hr_record_comparison' if company_registry else 'source_reference_and_local_employee_db' if cards and cards[0]['personal_data_source']=='LOCAL_EMPLOYEE_DB' else 'source_reference_and_self_report_only',**connection_status)

def reply(title,text,*,tables=(),sources=(),access_scope='SELF',**extra):
 return dict(kind='employee_work',title=title,text=text,tables=list(tables),sources=list(sources),access_scope=access_scope,synthetic=False,company='KEPCO',data_source='KEPCO_ORIGINAL',
  personal_record_verified=False,actual_submission_enabled=False,llm_calls=0,**extra)

def links(cards):
 seen={}
 for card in cards:
  for ref in card['sources']:seen[ref['id']]=dict(title='한전 원문 · '+ref['section'],path=ref['path'])
 return list(seen.values())

def recommendation(session,question,as_of=None):
    from . import hr_employee_work as work

    cards = catalog(session, question, as_of)
    requested = set(mentioned_programs(question))
    if requested:
        cards = [card for card in cards if card['title'] in requested]
    reference = session.get('mode') == 'reference'
    matches = [card['title'] for card in cards if card['situation_match'] == 'self_report_matches']
    pending = any(card['situation_match'] == 'unknown' for card in cards)
    if matches:
        text = ', '.join(matches) + '부터 확인해 보세요. 신청 전에는 회사 적용 여부와 접수 일정을 확인해 주세요.'
    elif pending:
        text = '아래 조건을 확인하면 신청을 준비할 수 있는 항목을 좁힐 수 있습니다.'
    else:
        text = '등록된 조건에 해당하는 항목이 없습니다. 아래에서 다른 조건을 확인할 수 있습니다.'

    rows = []
    for group in grouped_programs(cards):
        variants = group['programs']
        matching = [card for card in variants if card['situation_match'] == 'self_report_matches']
        unresolved = [card for card in variants if card['situation_match'] == 'unknown']
        focus = matching or unresolved or variants
        missing = dict.fromkeys(check['label'] for card in focus for check in card['checks']
                                if check['state'] == 'unknown' and check['id'] != 'company')
        status = '조건 일치' if matching else '추가 확인' if unresolved else '조건 다름'
        if missing:
            detail = ', '.join(missing)
        elif matching:
            detail = '신청 가능 여부·일정 확인'
        else:
            detail = ', '.join(dict.fromkeys(check['label'] for card in focus for check in card['checks']
                                             if check['state'] == 'fail' and check['id'] != 'company'))
        rows.append((' / '.join(card['title'] for card in variants), status, detail))

    sources = links(cards)
    if not requested:
        original = originals()[ABOLISHED]
        sources.append(dict(title='장기근속격려금 폐지 · ' + original['section'],
                            path='/api/benefits/hr/sources/' + original['id']))
    options = {} if reference else dict(welfare_profile=True, welfare_groups=choices(cards), followups=[])
    return reply('내 복지 추천', text,
                 tables=[work.grid('복지 추천 결과', ('제도', '조건 확인', '다음에 확인할 항목'), rows)],
                 sources=sources, access_scope='REFERENCE' if reference else 'SELF', **options)

def recommend(context):
 return recommendation(context.session,context.question,context.as_of)

def reference_preparation(session,question):
 from . import hr_employee_work as work
 mentioned=mentioned_programs(question)
 cards=[card for card in catalog(session,question) if card['title'] in mentioned]
 if not cards:
  return reply('복지 신청 항목 확인','복지 화면에서 원문과 연결된 제도를 선택해 주세요.',access_scope='REFERENCE')
 rows=[(card['title'],' · '.join(card['missing_information']),' · '.join(card['exceptions'])) for card in cards]
 return reply('복지 신청 준비','신청 내용과 준비한 증빙을 정리해 주세요. 실제 접수 방법은 담당 부서에서 확인할 수 있습니다.',
  tables=[work.grid('신청 전 확인할 항목',('제도','확인할 조건','추가 확인'),rows)],sources=links(cards),access_scope='REFERENCE')

def draft(context):
 from . import hr_employee_work as work,hr_work_catalog as forms
 values=work.upper_fields(context.question,forms.FORMS['benefit_request'].fields);named=mentioned_programs(context.question)
 if reason:=re.search(r'(?:신청\s*)?사유\s*(?:[:：=]\s*|[은는]\s*)([^\n,;]+)',context.question):values.setdefault('reason',reason[1].strip())
 if 'program' not in values and len(named)==1:values['program']=named[0]
 if hr_data_policy.team_public_demo() and context.session.get('personal_identity'):
  draft = store.make_draft('benefit_request',values)
  return dict(kind='employee_work',title=draft['title'],text='제도명과 신청 사유를 확인한 뒤 시연 인사담당자에게 검토를 요청할 수 있어요.',
   draft=draft,tables=[],sources=[],access_scope='SELF',synthetic=True,actual_submission_enabled=False,llm_calls=0)
 cards=catalog(context.session,context.question,context.as_of)
 if UNSUPPORTED.search(context.question) and not named:
  return reply('복지 근거 확인 필요','요청한 제도와 자격 조건을 허용된 복지 원문에서 확인하지 못했어요. 원문에서 확인된 제도를 선택해 주세요.',sources=links(cards),followups=['내 복지혜택 추천해줘'])
 card=next((c for c in cards if c['title']==values.get('program')),None)
 if not card and values.get('program'):return reply('복지 근거 확인 필요','원문에서 확인된 제도명을 선택해 주세요.',sources=links(cards))
 inquiry=card and card['request_mode']=='inquiry'
 if not hr_data_policy.reference_only() and context.session.get('personal_identity'):
  text='문의 내용을 입력하고 확인하면 시연 복리후생 담당자에게 전달됩니다.' if inquiry else '신청 정보를 채우고 확인하면 시연 복리후생 담당자에게 검토를 요청합니다. 결과는 내 복지 신청 상태에서 확인할 수 있습니다.'
 else:
  text='문의할 내용을 작성해 주세요.' if inquiry else '신청 내용과 증빙을 작성해 주세요. 실제 접수 방법은 담당 부서에서 확인해 주세요.'
 return reply(form_title(values.get('program')),text,
  draft=store.make_draft('benefit_request',values),attachment='benefit',welfare_profile=True,
  tables=[work.grid('신청에 확인할 원문과 누락값',('제도','필요한 정보·근거'),[(c['title'],' / '.join([*c['missing_information'],*c['exceptions']])) for c in ([card] if card else cards)])],sources=links([card] if card else cards))

def issues(context,values,conn=None):
 if hr_data_policy.team_public_demo() and context.session.get('personal_identity'):
  return ['팀 시연 복지 요청에는 제도명과 사유를 입력해 주세요. 회사 증빙 접수는 인사 담당자에게 확인해 주세요.'] if values.get('evidence') else []
 cards=catalog(context.session,as_of=context.as_of,conn=conn)
 card=next((c for c in cards if c['title']==values.get('program')),None)
 if not card:return ['보유 원문에서 확인된 복지 제도를 선택해 주세요.']
 if not hr_data_policy.reference_only() and context.session.get('personal_identity'):
  if code:=values.get('evidence'):
   proof=store.evidence_claims(context.identity,'benefit',code,conn)
   if not proof or proof.get('program')!=card['title'] or set(proof.get('source_ids',[]))!={source['id'] for source in card['sources']}:
    return ['이 제도에 첨부한 본인 증빙 문서 번호를 확인해 주세요.']
  # A review may be requested before eligibility has been established.
  return []
 return [*(('개인 조건 미확인: '+', '.join(card['missing_information']),) if card['missing_information'] else ()),
  '실제 인사 원장과 제출 증빙의 진위·적용 조건 검토가 필요합니다.',COMMON_HOLD]

def programs(context,conn=None):return catalog(context.session,context.question,context.as_of,conn)
def tenure(context,conn=None):return None

def evidence_reply(context, extracted):
 from . import hr_employee_work as work
 text=extracted['text']
 demo_proof=bool(re.search(r'시연용|가상\s*증빙|실제\s*영수증\s*아님|SYNTHETIC|DEMO[- ]ONLY',text,re.I))
 if demo_proof and hr_data_policy.reference_only():
  raise HTTPException(422,'가상·시연 증빙은 사용할 수 없어요. 본인의 실제 서류를 첨부해 주세요.')
 selected=re.search(r'제도명\s*[:：]\s*([^\n\r]+)',text)
 cards=catalog(context.session,as_of=context.as_of)
 card=next((c for c in cards if selected and c['title']==selected[1].strip()),None)
 if card is None:
  raise HTTPException(422,'제도명에 보유 원문에서 확인된 복지 제도를 적어 주세요. 확인되지 않은 제도는 연결하지 않습니다.')
 found=bool(re.search(r'영수증|납입\s*증명|재학\s*증명|근무\s*기록|활동\s*내역|신청\s*서류',text))
 complete=bool(found and extracted['extraction_complete'])
 claims=dict(program=card['title'],review_status='DEMO_TEXT_ONLY' if demo_proof else 'TEXT_ONLY_UNVERIFIED',source_ids=[r['id'] for r in card['sources']])
 code=store.register_evidence(context.identity,'benefit',extracted['sha256'],complete,claims)
 return reply('복지 증빙 기재 확인','서류의 기재 항목을 확인했습니다. 진위·본인 관계·최종 자격 검토는 완료되지 않았습니다.',
  tables=[work.grid('서류 기재 확인',('항목','상태'),[('제도명',card['title']),('증빙 표기','기재 확인' if complete else '확인 필요'),('진위·최종 검토','미완료')])],
  draft=store.make_draft('benefit_request',dict(program=card['title'],evidence=code if complete else '')),
  sources=links([card]),excerpt=text)
