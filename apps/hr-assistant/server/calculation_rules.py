"""Versioned, fail-closed numeric rules read from verified existing HR chunks.

No model, embedding or database call. Layout-recovered evidence is limited to
calculation references and never changes the general RAG allowlist.
"""
from functools import lru_cache
from pathlib import Path
from fractions import Fraction
from copy import deepcopy
import hashlib
import json
import re

ROOT=Path(__file__).resolve().parents[1]
from .hr_paths import WORKSPACE
PACKAGE=WORKSPACE/'outputs/klink_hr_unified_20261110/data-v3'
BUNDLE=ROOT/'server/data/hr-calculation-rules-20261115.json'
EXPECTED_BUNDLE_SHA='c4a18e40c6e519510a05d24783acb24cab22f8ab42b580f858e4905270085dad'
MESSAGE='계산 기준 청크의 원문·버전·검토 상태를 확인하지 못해 계산하지 않았어요. 기준 자료를 확인한 뒤 다시 시도해 주세요.'

class RulesUnavailable(ValueError):pass

def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
    return h.hexdigest()

def compact(text):return re.sub(r'\s+','',text)

def read_rows(path):
    with path.open(encoding='utf-8') as stream:
        for line in stream:
            if line.strip():yield json.loads(line)

def checked_path(relative,base=WORKSPACE):
    path=(base/relative).resolve()
    if not path.is_relative_to(base.resolve()):raise RulesUnavailable(MESSAGE)
    return path

def _bundle():
    if sha(BUNDLE)!=EXPECTED_BUNDLE_SHA:raise RulesUnavailable(MESSAGE)
    data=json.loads(BUNDLE.read_text(encoding='utf-8'))
    if (data['schema']!='klink-calculation-source-bindings-v1' or data['application_scope']!='CALCULATION_REFERENCE_ONLY'
        or data['company']!='KEPCO' or data['ktcs_applicable'] is not False or data['human_approved'] is not False):raise RulesUnavailable(MESSAGE)
    return data

def _paths(data):
    return [BUNDLE]+[checked_path(p) for p in data['inputs']]+list({checked_path(s['snapshot_relative_path'],PACKAGE) for s in data['sources']})

def capture(text,pattern):
    matches=list(re.finditer(pattern,compact(text)))
    if len(matches)!=1:raise RulesUnavailable(MESSAGE)
    return matches[0].groups()

def extract_parameters(sources):
    """Read numbers from reviewed clauses/cells; no constant fallback values."""
    text=lambda key:sources[key].get('_chunk_text',sources[key]['text'])
    day,week=capture(text('standard_hours'),r'1일(\d+)시간,주(\d+)시간')
    attendance,base=capture(text('annual'),r'1년간(\d+)퍼센트이상출근한직원에게는(\d+)일의연차유급휴가')
    threshold,initial,interval,gain=capture(text('annual'),r'(\d+)년이상근속한직원에대하여는최초(\d+)년을초과하는근속년수매(\d+)년에대하여제2항의연차유급휴가에(\d+)일을가산')
    cap,=capture(text('annual'),r'총휴가일수는(\d+)일을한도')
    unit,=capture(text('annual'),r'자유의사에따라(\d+)분단위로분할')
    month,monthly_days=capture(text('annual'),r'(\d+)개월개근시(\d+)일의유급휴가')
    rounding,=capture(text('rounding'),r'급여의(\d+)원미만단수는반올림')
    weekly,=capture(text('weekly_limit'),r'(\d+)시간을초과할수없으며')
    night_start,night_end=capture(text('night_window'),r'당일(\d+)시부터다음날(\d+)시까지')
    table=sources['allowance_table']
    rows=table.get('_chunk_rows',table['native']['rows'])
    if len(rows)!=5 or any(len(r)!=2 for r in rows):raise RulesUnavailable(MESSAGE)
    if not (compact(rows[1][0]).startswith('연장') and compact(rows[2][0]).startswith('야간') and '초과' in rows[3][0] and '휴가보상금' in rows[4][0]):raise RulesUnavailable(MESSAGE)
    overtime,divisor=capture(rows[1][1],r'통상임금×(\d+(?:\.\d+)?)/(\d+)')
    night,divisor2=capture(rows[2][1],r'통상임금×(\d+(?:\.\d+)?)/(\d+)')
    holiday,divisor3=capture(rows[3][1],r'통상임금×(\d+(?:\.\d+)?)/(\d+)')
    numerator,divisor4,leave_day=capture(rows[4][1],r'통상임금×(\d+)/(\d+)×(\d+)H')
    boundary,=capture(rows[3][0],r'1일(\d+)시간을초과')
    if len({divisor,divisor2,divisor3,divisor4})!=1 or int(numerator)!=1 or day!=leave_day or int(month)!=1:raise RulesUnavailable(MESSAGE)
    # The client and input contracts support ordinary 8h/40h work and the named
    # 80% attendance modes. A materially different rule needs a reviewed UI too.
    if (int(day),int(week),int(attendance))!=(8,40,80):raise RulesUnavailable(MESSAGE)
    return dict(standard_day_hours=int(day),standard_week_hours=int(week),leave_base_days=int(base),attendance_percent=int(attendance),
        bonus_start_years=int(threshold),initial_years=int(initial),bonus_interval_years=int(interval),bonus_days=int(gain),leave_cap_days=int(cap),
        leave_unit_minutes=int(unit),monthly_leave_days=int(monthly_days),hourly_divisor=int(divisor),
        overtime_rate=str(Fraction(overtime)),night_rate=str(Fraction(night)),holiday_over_rate=str(Fraction(holiday)),
        holiday_boundary_hours=int(boundary),rounding_unit=int(rounding),weekly_extra_hours=int(weekly),night_start_hour=int(night_start),night_end_hour=int(night_end))

def validate_source(source,active,allowed,original):
    if (source['human_approved'] is not False or source['ktcs_applicable'] is not False or source['general_rag_eligibility_changed'] is not False
        or hashlib.sha256(source['text'].encode()).hexdigest()!=source['text_sha256']):raise RulesUnavailable(MESSAGE)
    native=source.get('native');active_source=source['origin_type']=='ACTIVE_HR_CHUNK'
    if not active_source and (source['origin_type']!='CALCULATION_ONLY_LAYOUT_REVIEW' or not native or source['review_status']!='CODE_AND_NATIVE_LAYOUT_CHECKED'):raise RulesUnavailable(MESSAGE)
    joined=[]
    for ref in source['origin_refs']:
        row=(active if active_source else original).get(ref['chunk_id'])
        if not row or (active_source and ref['chunk_id'] not in allowed):raise RulesUnavailable(MESSAGE)
        for key in ('text_sha256','source_file_sha256','file_version_key'):
            if row[key]!=ref[key]:raise RulesUnavailable(MESSAGE)
        if hashlib.sha256(row['text'].encode()).hexdigest()!=ref['text_sha256']:raise RulesUnavailable(MESSAGE)
        if source['source_file_sha256']!=ref['source_file_sha256']:raise RulesUnavailable(MESSAGE)
        for fragment in ref['fragments']:
            a,b=fragment['start'],fragment['end']
            if not 0<=a<b<=len(row['text']) or row['text'][a:b]!=fragment['quote']:raise RulesUnavailable(MESSAGE)
            joined.append(fragment['quote'])
    if native and native['method']=='PDF_NATIVE_GRID_CELLS':
        target=[cell for row in native['rows'][1:] for cell in row]
        if [compact(x) for x in target]!=[compact(x) for x in joined]:raise RulesUnavailable(MESSAGE)
        if source['text']!='\n'.join(' | '.join(row) for row in native['rows']):raise RulesUnavailable(MESSAGE)
    elif compact(source['text'])!=''.join(map(compact,joined)):raise RulesUnavailable(MESSAGE)
    path=checked_path(source['snapshot_relative_path'],PACKAGE)
    if sha(path)!=source['source_file_sha256']:raise RulesUnavailable(MESSAGE)

@lru_cache(maxsize=2)
def _load(stamps):
    data=_bundle()
    for relative,expected in data['inputs'].items():
        if sha(checked_path(relative))!=expected:raise RulesUnavailable(MESSAGE)
    active={r['id']:r for r in read_rows(PACKAGE/'runtime-source-units.jsonl')}
    allowed={r['id'] for r in read_rows(PACKAGE/'allowed-sources.jsonl')}
    wanted={r['chunk_id'] for s in data['sources'] if s['origin_type']!='ACTIVE_HR_CHUNK' for r in s['origin_refs']}
    original={}
    corpus=WORKSPACE/'outputs/kepco_hr_full_20261102/data/reviewed_units.jsonl'
    with corpus.open(encoding='utf-8') as stream:
        for line in stream:
            if any('"'+key+'"' in line[:100] for key in wanted):
                row=json.loads(line);original[row['id']]=row
    sources={s['id']:s for s in data['sources']}
    if len(sources)!=len(data['sources']):raise RulesUnavailable(MESSAGE)
    for source in sources.values():
        validate_source(source,active,allowed,original)
        # Numeric extraction consumes the actual current chunk slices. The
        # binding file records locations and layout, rather than default rates.
        observed=[]
        source_rows=active if source['origin_type']=='ACTIVE_HR_CHUNK' else original
        for ref in source['origin_refs']:
            body=source_rows[ref['chunk_id']]['text']
            observed.extend(body[f['start']:f['end']] for f in ref['fragments'])
        source['_chunk_text']='\n'.join(observed)
        if source.get('native',{}):
            if source['native']['method']=='PDF_NATIVE_GRID_CELLS':
                source['_chunk_rows']=[source['native']['rows'][0]]+[observed[i:i+2] for i in range(0,len(observed),2)]
    return dict(version=data['version'],revision=EXPECTED_BUNDLE_SHA,parameters=extract_parameters(sources),sources=sources)

def load():
    try:
        data=_bundle()
        stamps=tuple((str(p),p.stat().st_mtime_ns,p.stat().st_size) for p in sorted(set(_paths(data))))
        return deepcopy(_load(stamps))
    except (OSError,KeyError,ValueError,TypeError,IndexError) as exc:
        raise RulesUnavailable(MESSAGE) from exc

PARAMETERS={
 'standard_day_hours':('1일 통상 근로시간','시간',['standard_hours']),
 'standard_week_hours':('1주 통상 근로시간','시간',['standard_hours']),
 'leave_base_days':('연차 기본일수','일',['annual','annual_example']),
 'attendance_percent':('출근율 기준','%',['annual']),
 'bonus_start_years':('근속 가산 시작','년',['annual']),
 'bonus_interval_years':('근속 가산 간격','년',['annual','annual_example']),
 'leave_cap_days':('연차 상한','일',['annual','annual_example']),
 'leave_unit_minutes':('연차 사용 단위','분',['annual']),
 'hourly_divisor':('시간급 환산 분모','',['allowance_table']),
 'overtime_rate':('연장·휴일 8시간 이내 가산율','배',['allowance_table']),
 'holiday_over_rate':('휴일 8시간 초과 가산율','배',['allowance_table']),
 'night_rate':('야간 별도 가산율','배',['allowance_table']),
 'weekly_extra_hours':('주간 일반 연장·휴일 범위','시간',['weekly_limit']),
 'rounding_unit':('최종 금액 반올림 단위','원',['rounding']),
 'night_start_hour':('야간 시작 시각','시',['night_window']),
 'night_end_hour':('야간 종료 시각','시',['night_window']),
}

def public_source(source):
    refs=source['origin_refs']
    return dict(id=source['id'],title=source['title'],section=source['section'],summary=source['text'],text=source['text'],
        text_sha256=source['text_sha256'],source_file_sha256=source['source_file_sha256'],origin_type=source['origin_type'],
        origin_chunk_ids=[r['chunk_id'] for r in refs],quotes=[dict(chunk_id=r['chunk_id'],**f) for r in refs for f in r['fragments']],
        summary_is_verbatim=source['origin_type']=='ACTIVE_HR_CHUNK',native_layout=source.get('native'),
        original_url=f"/api/calculators/rule-sources/{source['id']}/original" if source['snapshot_relative_path'].endswith('.pdf') else None,
        source_url=f"/api/calculators/rule-sources/{source['id']}",human_approved=False,ktcs_applicable=False)

def catalog(kind,policy=None,leave_mode='tenure',include_cash=True):
    policy=policy or load();p=policy['parameters']
    keys=['standard_day_hours','standard_week_hours']
    if kind=='work' or include_cash:keys+=['hourly_divisor','rounding_unit']
    if kind=='work':keys+=['overtime_rate','holiday_over_rate','night_rate','weekly_extra_hours','night_start_hour','night_end_hour']
    else:
        keys+=['leave_unit_minutes']
        if leave_mode=='tenure':keys+=['leave_base_days','attendance_percent','bonus_start_years','bonus_interval_years','leave_cap_days']
    used={sid for key in keys for sid in PARAMETERS[key][2]}
    if kind=='work' or include_cash:used.add('wage_scope')
    if kind=='leave' and include_cash:used.add('cash_conditions')
    parameters=[]
    for key in keys:
        label,unit,ids=PARAMETERS[key];value=p[key]
        if key.endswith('_rate'):value=float(Fraction(value))
        parameters.append(dict(key=key,label=label,value=value,unit=unit,source_ids=ids))
    return dict(version=policy['version'],revision=policy['revision'],source_mode='VERIFIED_CHUNKS',status='VERIFIED',
        parameters=parameters,sources=[public_source(s) for key,s in policy['sources'].items() if key in used],
        company='KEPCO',ktcs_applicable=False,independent_human_approval=False,policy_currency='UNVERIFIED',llm_calls=0)

def unavailable_catalog():
    return dict(status='UNAVAILABLE',source_mode='VERIFIED_CHUNKS',parameters=[],sources=[],formulae={},llm_calls=0)
