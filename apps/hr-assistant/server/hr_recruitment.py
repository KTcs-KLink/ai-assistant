"""Chat drafts and publication to the local K:LINK careers site."""
import asyncio
from dataclasses import asdict
from hashlib import sha256
import json
import logging
from pathlib import Path
import re
import unicodedata
from uuid import uuid4

from fastapi import HTTPException

from . import hr_employee_work as work, hr_form_fill, hr_preflight
from . import hr_recruitment_brief as brief
from . import hr_recruitment_custom as custom
from . import hr_recruitment_media as media
from . import hr_recruitment_templates as templates
from .hr_data_policy import LOCAL_HR_STAFF_ACCOUNT
from .hr_recruitment_autofill import role_from_reply
from . import hr_work_catalog as catalog, hr_work_store as store

TEMPLATE = catalog.FORMS['job_post']
SOURCE_FIELDS = (
    catalog.Field('workdays', '근무요일', required=False),
    catalog.Field('transport', '대중교통', required=False),
    catalog.Field('screening_result', '서류 발표', required=False),
    catalog.Field('screening_notice', '서류 발표 안내', required=False),
    catalog.Field('interview', '면접 일정', required=False),
    catalog.Field('interview_notice', '면접 안내', required=False),
    catalog.Field('onboarding', '교육 및 입사 일정', required=False),
    catalog.Field('notes', '기타 사항', 'multiline', False),
)
BASE_FIELDS = [asdict(field) for field in TEMPLATE.fields]
FIELDS = [*BASE_FIELDS, *(asdict(field) for field in SOURCE_FIELDS)]
ALL_FIELDS = (*TEMPLATE.fields,*SOURCE_FIELDS)
MAX_CUSTOM_FIELDS = len(FIELDS)+len(custom.EDITOR_FIELDS)+len(custom.JOB_KEYS)*(custom.MAX_JOBS-1)
FIELD_BY_KEY = {field['key']: field for field in FIELDS}
DEMO_AUTHOR = LOCAL_HR_STAFF_ACCOUNT
LOGGER = logging.getLogger(__name__)
STANDARD_DESIGN = {'layout':'standard-v2','title_palette':False}
JOBKOREA_REFERENCE = '50387087'
JOBKOREA_TEMPLATE_REQUEST = re.compile(r'(?:잡코리아|jobkorea)\s*(?:채용\s*)?공고',re.I)
REFERENCES = {
    row['id']:row for row in json.loads(Path(__file__).with_name('hr_recruitment_references.json').read_text(encoding='utf-8'))
}
REFERENCE_CONTEXT = re.compile(r'참고|기준|형식|양식|구성|서식|처럼')
REFERENCE_RULES = (
    ('50415944', re.compile(r'강사|(?:교육|인재개발)\s*(?:기획|운영|담당)|상담\s*품질|\b(?:trainer|TQA)\b',re.I)),
    ('50387087', re.compile(r'개발|엔지니어|보이스봇|챗봇|소프트웨어|전산|데이터|클라우드|'
                             r'\b(?:AI|DevOps|SRE|developer|engineer|software|cloud)\b',re.I)),
    ('50415944', re.compile(r'품질\s*관리|\bQA\b',re.I)),
)
TITLE_SUFFIX = re.compile(r'\s+(?:채용|모집)(?:\s*공고)?$')
TITLE_LAYOUTS = (
    ('technical', re.compile(r'데이터|분석|개발자|엔지니어|소프트웨어|프론트엔드|백엔드|전산|보안|클라우드|'
                             r'(?<![a-z0-9])(?:IT|AI|BI|SRE)(?![a-z0-9])', re.I)),
    ('customer', re.compile(r'상담|고객|콜\s*센터|컨택\s*센터|리테일|'
                            r'(?<![a-z0-9])(?:CS|CRM|VOC)(?![a-z0-9])', re.I)),
    ('people', re.compile(r'인사|채용|교육|인재|노무|온보딩|조직문화|'
                          r'(?<![a-z0-9])(?:HR|HRD|HRM)(?![a-z0-9])', re.I)),
    ('operations', re.compile(r'현장|물류|시설|안전|생산|품질|배송|재고|운영|정비|설비|시공')),
)
AUTO_THEME = re.compile(r'(?:(?:공고\s*)?제목|직무)(?:에)?\s*맞(?:게|춰(?:서)?|춤)\s*(?:디자인|색상|테마)'
                        r'|(?:디자인|색상|테마)(?:을|를|은|는)?\s*자동(?:으로)?')

JOB = re.compile(r'(?:채용|모집|구인|잡코리아|jobkorea)\s*공고',re.I)
HIRING_LANGUAGE = re.compile(r'채용|모집|구인|뽑|정규직|계약직|인턴|기간제')
CREATE = re.compile(r'작성|만들|꾸며|디자인|써\s*(?:줘|주세)|기안')
HOLD = re.compile(
    r'(?:게시|업로드|공개|등록|올리)\s*(?:까지\s*)?(?:[은는을를]\s*)?'
    r'(?:하?지\s*(?:마|말)|하지\s*않|보류|없이|안\s*해)|(?:초안|디자인|미리\s*보기)\s*(?:까지만|만(?!들))'
    r'|(?:승인|확인)\s*요청\s*(?:을?\s*취소|하지\s*(?:마|말)|보류)'
)
PUBLISH = re.compile(
    r'(?:게시|업로드|등록|공개)\s*(?:까지|도)?\s*(?:자동으로\s*)?'
    r'(?:해\s*(?:줘|주세요|줄래(?:요)?|주라)|부탁(?:해|합니다))'
    r'|(?:홈페이지|채용\s*(?:사이트|페이지)|웹\s*사이트)\s*(?:에(?:도)?|로)\s*'
    r'(?:자동으로\s*)?올려\s*(?:줘|주세요|줄래(?:요)?|주라)'
    r'|(?:홈페이지|채용\s*(?:사이트|페이지)|웹\s*사이트)\s*(?:에(?:도)?|로)\s*'
    r'(?:자동으로\s*)?(?:게시|업로드|등록|공개)(?:까지)?\s*해\s*(?:줘|주세요|줄래(?:요)?)'
)
COMMAND_PREFIX = re.compile(r'^\s*(?:그리고\s*|이어서\s*|마지막으로\s*)?(?:회사\s*)?'
                            r'(?:채용\s*)?(?:홈페이지|웹\s*사이트|사이트|페이지|게시|업로드|공개|등록|초안|디자인|담당자|승인|확인)')
REVIEW_REQUEST = re.compile(r'(?:(?:담당자(?:에게|한테)?|인사\s*담당자)\s*)?(?:승인|확인|컨펌)\s*(?:을?\s*요청|받아)\s*(?:해?\s*줘|해?\s*주세요|줘|주세요|부탁해)')
CONTINUE_PUBLISH = re.compile(r'^(?:(?:이|그|위|방금|기존)\s*(?:채용\s*)?공고\s*[을를은는]?\s*)?'
                              r'(?:그대로\s*)?올려\s*(?:줘|주세요|줄래(?:요)?|주라)[.!\s]*$')
UNCONNECTED_SITE = re.compile(r'https?://|(?:실제|운영\s*중인)\s*(?:회사\s*)?(?:채용\s*)?(?:홈페이지|사이트|웹사이트)',re.I)
SMALL_COUNTS = {name:str(index) for index,name in enumerate(
    ('','한','두','세','네','다섯','여섯','일곱','여덟','아홉','열')) if name}
HEADCOUNT = r'(?:\d{1,5}|'+'|'.join(SMALL_COUNTS)+r')\s*명'
INTRO = re.compile(
    r'^\s*([가-힣A-Za-z0-9· ]{1,28}(?:팀|부서|센터|본부))에서\s+'
    r'([^\n,.;!?]{2,45}?)(?:\s+('+HEADCOUNT+r'))?[을를]\s+'
    r'(?:(정규직|계약직|기간제|인턴|시간제)(?:으로|로)\s*)?(?:뽑|채용|모집)',
    re.MULTILINE,
)
BRIEF_INTRO = re.compile(
    r'^\s*([가-힣A-Za-z0-9· ]{1,28}(?:팀|부서|센터|본부))\s+'
    r'([^\n,.;!?]{2,45}?)\s+(정규직|계약직|기간제|인턴|시간제)\s+(\d{1,5})\s*명(?=[\s,.;!?]|$)',
    re.MULTILINE,
)
TEXT_TEMPLATE_OPENING = re.compile(
    r'^(?P<role>[A-Za-z가-힣][A-Za-z가-힣0-9 +#&·/()_.-]{1,59}?)'
    r'(?:\s+(?P<headcount>'+HEADCOUNT+r'))?[을를]?\s+'
    r'(?:(?P<employment>정규직|계약직|기간제|인턴|시간제)(?:으로|로)\s+)?'
    r'(?:(?:채용|모집)(?:합니다|해요|할게요|할\s*예정입니다)|뽑(?:습니다|아요|을게요))(?=[\s,.;!]|$)'
    r'|^(?P<heading>[A-Za-z가-힣][A-Za-z가-힣0-9 +#&·/()_.-]{1,59}?)\s+'
    r'(?:채용|모집)(?:\s*공고)?(?=[\n,.;!]|$)'
)
PLACEHOLDER = re.compile(r'(?:미정|추후\s*(?:결정|안내)|공란|미입력|확인\s*필요|[-–—])')
PARTS = re.compile(r'\n+|(?<=[!?])[ \t]+|(?<=\.)[ \t]+(?=[^0-9])')
PAY_UNITS = {'시급':'시급','일급':'일급','주급':'주급','월급':'월','연봉':'연봉'}
PAY_LABEL = r'(시급|일급|주급|월급|연봉)\s*(?:(?:은|는|이|을|으로|로)\s*)?[:=]?\s*'
APPLY_PARTICLE = re.compile(r'^((?:채용\s*)?(?:홈페이지|사이트)|온라인|이메일|방문|잡코리아)(?:으로|로|에서)$')
ALIASES = {
    'role': ('모집 분야', '모집 직무', '채용 직무', '직무명', '포지션', '공고 제목', '채용공고 제목', '제목'),
    'department': ('담당 부서', '소속 부서', '채용 부서', '근무 부서', '팀'),
    'employment': ('고용형태', '고용 유형', '근무 형태', '계약 형태'),
    'duties': ('모집 업무', '담당 업무', '업무 내용', '업무'),
    'requirements': ('지원 자격', '자격 요건', '지원 조건', '요건', '자격'),
    'start': ('접수 시작일', '지원 시작일', '접수 시작'),
    'end': ('접수 마감일', '지원 마감일', '접수 마감', '마감일', '마감'),
    'apply': ('접수 방법', '신청 방법', '지원 경로', '지원'),
    'location': ('근무 장소', '근무 지역'),
    'headcount': ('채용 인원', '인원'),
    'pay': ('보수', '급여 조건', '임금'),
    'hours': ('근무 일정', '근무 시간', '근무 조건', '근무시간대', '근무 요일'),
    'career': ('경력 요건', '필요 경력', '경력 조건'),
    'education': ('학력 요건', '학력 조건'),
    'preferred': ('우대 사항', '우대', '우대 요건', '우대조건'),
    'benefits': ('복지', '복리 후생'),
    'steps': ('채용 절차', '전형 단계', '전형 순서', '전형'),
    'documents': ('필요 서류', '지원 서류', '제출 자료', '지원 양식'),
    'workdays': ('근무 요일', '출근 요일'),
    'transport': ('교통편', '인근 역'),
    'screening_result': ('서류 합격자 발표', '서류전형 결과 발표'),
    'interview': ('면접일', '면접 일시'),
    'onboarding': ('입사 일정', '교육 일정'),
    'notes': ('기타', '유의 사항'),
    '_period': ('접수 기간', '지원 기간', '모집 기간', '채용 기간', '접수'),
}
LABELS = hr_form_fill.field_labels(FIELDS)
for key, spellings in ALIASES.items():
    LABELS.update({hr_form_fill.compact(spelling):key for spelling in spellings})
FIELD_LINE = re.compile(
    r'^\s*(?:[-*]\s*)?(?:' + '|'.join(hr_form_fill.spaced(label) for label in sorted(LABELS,key=len,reverse=True))
    + r')(?:\s*[:=]|[은는]\s+)',
)

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS hr_recruitment_notice (
        id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES accounts(id),
        fields TEXT NOT NULL, theme TEXT NOT NULL CHECK(theme IN ('signature','midnight','paper')),
        status TEXT NOT NULL CHECK(status IN ('draft','published','withdrawn')),
        auto_publish INTEGER NOT NULL CHECK(auto_publish IN (0,1)), revision INTEGER NOT NULL,
        digest TEXT NOT NULL, updated_at TEXT NOT NULL, published_at TEXT,
        design TEXT NOT NULL DEFAULT '', image_id TEXT NOT NULL DEFAULT '',
        benefits_image_id TEXT NOT NULL DEFAULT '', role_proposals TEXT NOT NULL DEFAULT '')""",
    """CREATE UNIQUE INDEX IF NOT EXISTS hr_recruitment_unique_publication
       ON hr_recruitment_notice(owner,digest) WHERE status='published'""",
    """CREATE TABLE IF NOT EXISTS hr_recruitment_approval (
        notice_id TEXT NOT NULL REFERENCES hr_recruitment_notice(id), revision INTEGER NOT NULL,
        fields TEXT NOT NULL, theme TEXT NOT NULL, digest TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('pending','approved','returned','cancelled')),
        requested_at TEXT NOT NULL, decided_at TEXT, reviewer TEXT, note TEXT NOT NULL DEFAULT '',
        design TEXT NOT NULL DEFAULT '', image_id TEXT NOT NULL DEFAULT '',
        benefits_image_id TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(notice_id,revision))""",
    media.SCHEMA,
    """CREATE INDEX IF NOT EXISTS hr_recruitment_media_by_state
       ON hr_recruitment_media(state,created)""",
)


def can_request_review(identity):
    return identity['username'] == DEMO_AUTHOR


def references():
    return [reference_view(row) for row in REFERENCES.values()]


def reference_view(row):
    return {key:value for key,value in row.items() if key not in {'source_sections','body_sha256'}}


def requested_reference(prompt):
    if not REFERENCE_CONTEXT.search(prompt):
        return None
    compact = hr_form_fill.compact(prompt)
    for row in REFERENCES.values():
        if row['id'] in compact or any(hr_form_fill.compact(row[field]) in compact for field in ('name','title')):
            return row['id']
    return None


def role_reference(role):
    key = next((key for key,pattern in REFERENCE_RULES if pattern.search(role)), '50292071')
    return reference_view(REFERENCES[key])


def preserve_pay_unit(value, content):
    labelled = re.match(PAY_LABEL+r'(?=\d)',value)
    if labelled:
        return PAY_UNITS[labelled[1]]+' '+value[labelled.end():]
    if not re.fullmatch(r'\d[\d,.]*\s*(?:만\s*|천\s*)?원',value):
        return value
    units = set()
    for amount in re.finditer(re.escape(value),content):
        if label := re.search(PAY_LABEL+r'$',content[max(0,amount.start()-24):amount.start()]):
            units.add(PAY_UNITS[label[1]])
    return next(iter(units))+' '+value if len(units)==1 else value


def prepare_prompt(prompt, as_of, *, continuation=False, previous_missing=(), jobkorea_template=False):
    text = unicodedata.normalize('NFKC', prompt).strip()
    hr_form_fill.checked_text(text)
    if hr_preflight.PRIVATE.search(hr_preflight.normalize(text)):
        raise HTTPException(422,'개인 연락처나 인증정보를 제외하고 채용공고 내용을 다시 입력해 주세요.')
    chunks = [part.strip() for part in PARTS.split(text) if part.strip()]
    instructions = [part for part in chunks if not FIELD_LINE.match(part) and not part.startswith(('"', "'", '>', '「', '“'))]
    command_text = '\n'.join(instructions)
    hold = bool(HOLD.search(command_text))
    request_review = bool(PUBLISH.search(command_text) or REVIEW_REQUEST.search(command_text)
                          or continuation and CONTINUE_PUBLISH.fullmatch(command_text)) and not hold

    payload = '\n'.join(part for part in chunks if not (
        part in instructions and COMMAND_PREFIX.match(part) and (PUBLISH.search(part) or REVIEW_REQUEST.search(part) or HOLD.search(part))
    ))
    hiring_topic = JOB.search(command_text) or '공고' in command_text and HIRING_LANGUAGE.search(command_text)
    title_request = bool(hiring_topic and (CREATE.search(command_text) or request_review or hold))
    content = hr_form_fill.form_content(payload, 'employee:job_post', TEMPLATE.title) if JOB.search(command_text) and title_request else payload
    given, unlabelled = hr_form_fill.label_values(content,FIELDS,LABELS)
    issues = []
    destination = command_text
    for row in REFERENCES.values():
        destination = destination.replace(row['source_url'],'')
    if not hold and UNCONNECTED_SITE.search(destination) and PUBLISH.search(command_text):
        issues.append('게시할 수 있는 곳은 시연용 채용 홈페이지예요. 작성한 공고를 확인해 주세요.')
    intro = INTRO.search(content)
    brief_intro = BRIEF_INTRO.search(content)
    first_line = re.split(r'[\n,;]',content,maxsplit=1)[0].strip()
    bare_role = None
    if jobkorea_template and not continuation and not (intro or brief_intro or given.get('role')):
        opening = TEXT_TEMPLATE_OPENING.match(content)
        if opening and (role := role_from_reply(opening['role'] or opening['heading'])):
            given['role'] = role
            for key in ('headcount','employment'):
                if opening[key]:
                    given.setdefault(key,opening[key])
        elif not (FIELD_LINE.match(first_line) or JOB.search(first_line)):
            bare_role = role_from_reply(first_line)
            if bare_role:
                given['role'] = bare_role
    is_brief = bool(intro or brief_intro or given.get('role') and (
        jobkorea_template or (given.get('department') or given.get('employment')) and len(given)>=3
    ))
    reference_id = requested_reference(text)
    if not continuation and not (is_brief or title_request or reference_id and CREATE.search(command_text)):
        raise HTTPException(422,'작성할 직무와 채용 조건을 알려 주세요. 고용 형태와 접수 기간도 입력할 수 있어요.')
    meaningful = re.sub(r'^(?:아래|이|다음)\s*(?:내용|조건)(?:으로)?[\s:.,]*$', '', unlabelled.strip())
    if bare_role and meaningful == first_line:
        meaningful = ''
    labeled_fields = any(FIELD_LINE.match(part) for part in chunks)
    narrative = meaningful and (not labeled_fields or len(meaningful) >= 30) and (
        jobkorea_template and is_brief or HIRING_LANGUAGE.search(text)
    )
    short_reply = continuation and meaningful and not (labeled_fields or hold or request_review or reference_id)
    if narrative or short_reply:
        labels = {field['key']:field['label'] for field in FIELDS}
        labels['_period'] = '접수 기간'
        extracted = brief.extract(content,labels,previous_missing)
        if not labeled_fields and not jobkorea_template:
            given.update(extracted)
        else:
            for key,value in extracted.items():
                given.setdefault(key,value)
    if period := given.pop('_period', ''):
        if PLACEHOLDER.fullmatch(period.strip()):
            given.update(start='',end='')
        else:
            try:
                days = hr_form_fill.date_range(period,as_of)
            except HTTPException:
                days = []
            if len(days)==2:
                given.setdefault('start',str(days[0]))
                given.setdefault('end',str(days[1]))
            else:
                issues.append('접수 기간의 시작일과 마감일을 알려 주세요.')
    if intro:
        department = intro[1].strip()
        if not given.get('department') or department.endswith(given['department']):
            given['department'] = department
        given.setdefault('role',intro[2].strip())
        if intro[3]:
            given.setdefault('headcount',intro[3])
        if intro[4]:
            given.setdefault('employment',intro[4])
    elif brief_intro:
        for key,value in zip(('department','role','employment','headcount'),brief_intro.groups(),strict=True):
            given.setdefault(key,value.strip())
    if not given.get('employment') and (kind := re.search(r'(정규직|계약직|기간제|인턴|시간제)(?:으로|로)\s*(?:뽑|채용|모집)',content)):
        given['employment'] = kind[1]
    if not given.get('headcount') and (count := re.search(r'(?<!\d)(\d{1,5})\s*명\s*(?:을?\s*뽑|을?\s*채용|을?\s*모집)',content)):
        given['headcount'] = count[1]

    if AUTO_THEME.search(command_text):
        theme = 'auto'
    elif re.search(r'(?:네이비|남색|다크|midnight|navy).{0,12}(?:톤|테마|디자인|스타일|으로|바꿔)',command_text,re.I):
        theme = 'midnight'
    elif re.search(r'(?:미니멀|화이트|흰색|심플|미니멀한).{0,12}(?:톤|테마|디자인|스타일|하게|으로)',command_text):
        theme = 'paper'
    elif re.search(r'(?:레드|빨간색|기본).{0,12}(?:톤|테마|디자인|스타일|으로)',command_text):
        theme = 'signature'
    else:
        theme = None

    values = {}
    for key,value in given.items():
        if not value.strip() or PLACEHOLDER.fullmatch(value.strip()):
            values[key] = ''
            continue
        if key == 'headcount':
            value = re.sub(r'\s*명$', '', value.strip(' .!'))
            value = SMALL_COUNTS.get(value,value)
        elif key == 'pay':
            value = preserve_pay_unit(value,content)
        elif key == 'apply' and (route := APPLY_PARTICLE.fullmatch(value)):
            value = route[1]+' 접수'
        try:
            normalized = hr_form_fill.normalize_field(FIELD_BY_KEY[key],value,as_of)
        except HTTPException:
            normalized = ''
        if normalized:
            values[key] = normalized
        elif value:
            issues.append(f'{FIELD_BY_KEY[key]["label"]} 형식을 확인해 주세요.')
    if continuation and not (values or issues or request_review or hold or theme or reference_id):
        issues.append('보완할 내용을 문장으로 알려 주세요. 예: SQL 사용 경험이 있는 분을 뽑고 온라인으로 접수할게요.')
    intent = False if hold else True if request_review else None if continuation else not jobkorea_template
    return values, theme, intent, issues


def checked_values(values, *, customized=False):
    normalized = {key:unicodedata.normalize('NFKC',value).strip() for key,value in values.items()}
    for value in normalized.values():
        hr_form_fill.checked_text(value)
        if hr_preflight.PRIVATE.search(hr_preflight.normalize(value)):
            raise HTTPException(422,'공고에는 개인 연락처나 인증정보를 넣을 수 없어요.')
    extras = custom.extra_fields(ALL_FIELDS,normalized) if customized else ()
    clean = work.verify_fields('job_post',normalized,extra_fields=(*SOURCE_FIELDS,*extras))
    return {key:value for key,value in clean.items() if not PLACEHOLDER.fullmatch(value)}


def missing_information(values, as_of, *, customized=False):
    if customized:
        return custom.missing_information(ALL_FIELDS,values,as_of)
    missing = work.missing_fields('job_post',values)
    issues = ['이미 접수가 끝난 일정이에요. 접수 마감일을 확인해 주세요.'] if values.get('end','9999') < as_of.isoformat() else []
    return missing, issues


def ensure_schema(conn):
    for statement in SCHEMA:
        conn.execute(statement)
    for table in ('hr_recruitment_notice', 'hr_recruitment_approval'):
        columns = f'PRAGMA table_info({table})'
        expected = {'design','image_id','benefits_image_id'}
        if table == 'hr_recruitment_notice':
            expected.add('role_proposals')
        additions = expected - {column['name'] for column in conn.execute(columns)}
        if not additions:
            continue
        # Recheck under the write lock if the core and gateway both opened an older database.
        if not conn.in_transaction:
            conn.execute('BEGIN IMMEDIATE')
        existing = {column['name'] for column in conn.execute(columns)}
        for name in sorted(additions - existing):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")


def notice_title(role):
    role = role or '직무 미입력'
    return role if TITLE_SUFFIX.search(role) else f'{role} 채용'


def title_category(role):
    title = TITLE_SUFFIX.sub('', role or '')
    return next((name for name, pattern in TITLE_LAYOUTS if pattern.search(title)), 'general')


def select_design(role, previous, previous_role, theme, prior_theme, standard=False, reference_id=None,
                  use_references=False, jobkorea_template=False, customized=False):
    same_title = role == previous_role
    previous_reference = previous.get('reference') if previous else None
    if jobkorea_template:
        reference = previous_reference or reference_view(REFERENCES[JOBKOREA_REFERENCE])
        design = {**STANDARD_DESIGN,'reference':reference,'reference_locked':True,'jobkorea_template':True}
        if customized:
            design['custom_recruitment'] = True
        return 'signature', store.encode(design)
    if standard or use_references or reference_id or previous and previous['layout']=='standard-v2':
        design = dict(STANDARD_DESIGN)
        if reference_id:
            design.update(reference=reference_view(REFERENCES[reference_id]),reference_locked=True)
        elif previous_reference and (same_title or previous.get('reference_locked')):
            design.update(reference=previous_reference,reference_locked=bool(previous.get('reference_locked')))
        elif (use_references or previous_reference) and role:
            design.update(reference=role_reference(role),reference_locked=False)
        return 'signature', store.encode(design)
    if prior_theme and not previous and same_title and theme != 'auto':
        return theme or prior_theme, ''
    if previous and same_title:
        layout = previous['layout']
    else:
        layout = title_category(role)

    if theme is None:
        if previous:
            theme = 'auto' if previous['title_palette'] else prior_theme
        else:
            theme = prior_theme if prior_theme and prior_theme != 'signature' else 'auto'
    return ('signature' if theme == 'auto' else theme,
            store.encode({'layout': layout, 'title_palette': theme == 'auto'}))


def approved_content(conn, approval):
    design = json.loads(approval['design']) if approval['design'] else {}
    customized = bool(design.get('custom_recruitment'))
    clean = checked_values(json.loads(approval['fields']),customized=customized)
    artwork = media.info(conn,approval['image_id'])
    if approval['image_id'] and (not artwork or artwork['state']!='ready'):
        raise HTTPException(409,'승인할 공고 이미지를 확인하지 못했어요.')
    benefits = media.info(conn,approval['benefits_image_id'])
    if approval['benefits_image_id'] and (not benefits or benefits['state'] != 'ready'):
        raise HTTPException(409,'승인할 복리후생 이미지를 확인하지 못했어요.')
    snapshot = (approval['image_id'],artwork['digest']) if artwork else None
    benefits_snapshot = (approval['benefits_image_id'],benefits['digest']) if benefits else None
    digest = notice_digest(approval['theme'],clean,approval['design'],snapshot,benefits_snapshot)
    return clean, digest, design


def notice_digest(theme, fields, design, artwork=None, benefits_artwork=None):
    snapshot = [theme, fields]
    if design:
        snapshot.append(design)
    if artwork:
        snapshot.append(artwork)
    if benefits_artwork:
        snapshot.append(('benefits',*benefits_artwork))
    return sha256(store.encode(snapshot).encode()).hexdigest()


def find_owned(conn, identity, notice_id):
    row = conn.execute('SELECT * FROM hr_recruitment_notice WHERE id=? AND owner=?',(notice_id,identity['id'])).fetchone()
    if not row:
        raise HTTPException(404,'본인이 작성한 채용공고를 찾지 못했어요.')
    return row


def current_review(conn, row):
    return conn.execute(
        'SELECT * FROM hr_recruitment_approval WHERE notice_id=? AND revision=?',
        (row['id'],row['revision']),
    ).fetchone()


def image_view(conn, notice_id, image_id, prefix, artwork=None):
    artwork = artwork or media.info(conn,image_id)
    if not artwork or artwork['state'] != 'ready':
        return None
    return dict(url=f'{prefix}/{notice_id}/image/{image_id}',width=artwork['width'],height=artwork['height'])


def render_notice(conn, row, as_of, identity=None, issues=(), review=None, *, reviewer=False, include_markup=True):
    fields = json.loads(row['fields'])
    role = fields.get('role')
    design = json.loads(row['design']) if row['design'] else None
    customized = bool(design and design.get('custom_recruitment'))
    title = fields.get('title') if customized else None
    title = title or (notice_title(role) if design else f'{role or "직무 미입력"} 채용')
    artwork = media.info(conn,row['image_id'])
    artwork_state = artwork['state'] if artwork else 'none'
    if row['status'] == 'published':
        prefix = '/api/benefits/hr/careers'
    elif reviewer:
        prefix = '/api/control/admin/recruitment-approvals'
    else:
        prefix = '/api/benefits/hr/work/recruitment'
    image = image_view(conn,row['id'],row['image_id'],prefix,artwork)
    benefits_image = image_view(conn,row['id'],row['benefits_image_id'],prefix)
    missing, field_issues = missing_information(fields,as_of,customized=customized)
    template = None
    if customized and (reference := design.get('custom_template')):
        template = templates.read(conn,reference['code'],reference['version'])
        field_issues.extend(templates.layout_issues(template,fields))
    phase = ('접수 일정 미입력' if (not customized and not fields.get('start')) or not fields.get('end') else
             '접수 예정' if fields.get('start','') > as_of.isoformat() else
             '접수 마감' if fields['end'] < as_of.isoformat() else
             '접수 마감일 확정' if customized and not fields.get('start') else '접수 중')
    visible_values = fields if identity or not customized else {key:value for key,value in fields.items() if key!='unmapped'}
    public = dict(id=row['id'],title=title,values=visible_values,theme=row['theme'],design=design,image=image,benefits_image=benefits_image,
                  synthetic=True,published_at=row['published_at'],phase=phase,
                  url=f'/careers/{row["id"]}' if row['status']=='published' else None)
    if template and include_markup:
        public['template_html'] = templates.render(template,fields)
    if identity:
        status = row['status']
        if status=='draft' and review:
            status = {'pending':'pending_review','returned':'returned','approved':'approved'}.get(review['state'],status)
        approval = {key:review[key] for key in ('state','revision','requested_at','decided_at','reviewer','note')} if review else None
        guided = not reviewer and row['status']=='draft' and bool(row['role_proposals'])
        reference = ((design or {}).get('reference') or {})
        visible_fields = FIELDS if reference.get('source_layout') else BASE_FIELDS
        form_fields = ([asdict(field) for field in custom.editor_fields(ALL_FIELDS,fields)] if customized else
                       [field for field in visible_fields if field['key'] != 'introduction' or guided or fields.get('introduction')])
        public.update(status=status,revision=row['revision'],auto_review=bool(row['auto_publish']),
                      can_request_review=can_request_review(identity),missing=missing,
                      issues=[*issues,*field_issues],fields=form_fields,approval=approval,artwork_state=artwork_state)
        if guided:
            public['role_proposals'] = json.loads(row['role_proposals'])
        if customized:
            public['warnings'] = custom.warnings(fields)
            public['review_history'] = [dict(entry) for entry in conn.execute('''
                SELECT revision,state,requested_at,decided_at,reviewer,note FROM hr_recruitment_approval
                WHERE notice_id=? ORDER BY revision DESC''',(row['id'],))]
    return public


def owned_notice(identity, as_of, notice_id):
    with store.connection() as conn:
        ensure_schema(conn)
        row = find_owned(conn,identity,notice_id)
        return render_notice(conn,row,as_of,identity,review=current_review(conn,row))


def latest_notice(identity, as_of):
    with store.connection() as conn:
        ensure_schema(conn)
        row = conn.execute("""SELECT * FROM hr_recruitment_notice
            WHERE owner=? ORDER BY updated_at DESC,rowid DESC LIMIT 1""",(identity['id'],)).fetchone()
        return render_notice(conn,row,as_of,identity,review=current_review(conn,row)) if row else None


def archive(identity):
    with store.connection() as conn:
        ensure_schema(conn)
        rows = conn.execute('''SELECT n.id,n.revision,n.status,n.fields,n.updated_at,r.state FROM hr_recruitment_notice n
            LEFT JOIN hr_recruitment_approval r ON r.notice_id=n.id AND r.revision=n.revision
            WHERE n.owner=? ORDER BY n.updated_at DESC,n.rowid DESC''',(identity['id'],))
        items = []
        for row in rows:
            fields = json.loads(row['fields'])
            status = row['status']
            if status=='draft':
                status = {'pending':'pending_review','returned':'returned','approved':'approved'}.get(row['state'],status)
            items.append(dict(id=row['id'],revision=row['revision'],status=status,updated_at=row['updated_at'],
                              title=fields.get('title') or notice_title(fields.get('role'))))
        return items


def save_notice(identity, as_of, values, theme=None, intent=None, *, notice_id=None, revision=0,
                replace=False, issues=(), regenerate=False, request_id=None, reference_id=None, use_references=False,
                uploads=None, remove_benefits_image=False, role_proposals=None, jobkorea_template=False, customized=False,
                template_choice=None):
    if reference_id and reference_id not in REFERENCES:
        raise HTTPException(422,'저장된 참고 공고를 선택해 주세요.')
    uploads = uploads or {}
    with store.connection(write=True) as conn:
        ensure_schema(conn)
        requested_notice_id = None
        if request_id:
            seed = store.encode(['recruitment-chat-turn',identity['id'],request_id])
            requested_notice_id = sha256(seed.encode()).hexdigest()[:32]
            replay = conn.execute('SELECT * FROM hr_recruitment_notice WHERE id=? AND owner=?',
                                  (requested_notice_id,identity['id'])).fetchone()
            if replay:
                return render_notice(conn,replay,as_of,identity,review=current_review(conn,replay))
        prior = find_owned(conn,identity,notice_id) if notice_id else None
        previous_review = current_review(conn,prior) if prior else None
        previous_fields = json.loads(prior['fields']) if prior else {}
        previous_design = json.loads(prior['design']) if prior and prior['design'] else None
        customized = customized or bool(previous_design and previous_design.get('custom_recruitment'))
        if prior and (prior['status']!='draft' or revision!=prior['revision'] or
                      not customized and previous_review and previous_review['state']=='approved'):
            raise HTTPException(409,'공고 상태가 바뀌었어요. 최신 초안에서 다시 시도해 주세요.')
        if customized and previous_review and previous_review['state']=='pending':
            raise HTTPException(409,'담당자가 확인 중인 공고예요. 보완 요청을 받은 뒤 수정할 수 있어요.')
        jobkorea_template = customized or jobkorea_template or bool(previous_design and previous_design.get('jobkorea_template'))
        if jobkorea_template and (regenerate or uploads):
            raise HTTPException(422,'잡코리아 글 전용 서식은 본문과 표를 편집할 수 있어요.')
        merged = {**({} if replace else previous_fields),**values}
        clean = checked_values(merged,customized=customized)
        if customized and custom.job_count(clean)>custom.job_count(previous_fields):
            raise HTTPException(422,custom.ONE_JOB_MESSAGE)
        role = clean.get('role')
        if role_proposals is None and prior and role == previous_fields.get('role') and prior['role_proposals']:
            role_proposals = {} if replace else json.loads(prior['role_proposals'])
        if role_proposals is not None:
            role_proposals = {key:value for key,value in role_proposals.items() if key not in clean and key not in values}
        proposal_body = '' if role_proposals is None else store.encode(role_proposals)
        standard = media.enabled() and not jobkorea_template
        draft_uses_references = use_references or bool(request_id) or bool(proposal_body) or bool(
            prior and not previous_fields.get('role') and role and standard)
        theme, design = select_design(role,previous_design,previous_fields.get('role'),theme,prior['theme'] if prior else None,
                                      standard or bool(uploads),reference_id,draft_uses_references,jobkorea_template,customized)
        template = None
        if customized:
            if template_choice is None and previous_design and (saved := previous_design.get('custom_template')):
                template_choice = (saved['code'],saved['version'])
            if template_choice and template_choice[0]!='기본':
                template = templates.read(conn,*template_choice)
                design = store.encode({**json.loads(design),'custom_template':templates.reference(template)})
        if regenerate and (not prior or not role or not standard):
            raise HTTPException(422,'이미지를 만들려면 작성 중인 공고의 제목을 먼저 입력해 주세요.')
        requested = intent if intent is not None else bool(prior and prior['auto_publish'])
        if requested and role_proposals:
            issues = [*issues,'직무에 맞춰 작성한 문구를 먼저 확인하고 저장해 주세요.']
        if issues:
            requested = False
        missing, field_issues = missing_information(clean,as_of,customized=customized)
        field_issues.extend(templates.layout_issues(template,clean))
        review_ready = requested and can_request_review(identity) and not (missing or issues or field_issues)
        body = store.encode(clean)
        digest = notice_digest(theme,clean,design)
        # A new chat turn owns its draft and artwork. Clients without a turn ID still reuse an identical draft.
        if review_ready and not prior and not requested_notice_id:
            duplicate = conn.execute(
                """SELECT n.* FROM hr_recruitment_notice n
                   WHERE n.owner=? AND n.digest=?
                   AND (n.status='published' OR (n.status='draft' AND (n.auto_publish=1 OR EXISTS (
                       SELECT 1 FROM hr_recruitment_approval r
                       WHERE r.notice_id=n.id AND r.revision=n.revision AND r.state='approved'
                   ))))
                   ORDER BY n.status='published' DESC LIMIT 1""",
                (identity['id'],digest),
            ).fetchone()
            if duplicate:
                return render_notice(conn,duplicate,as_of,identity,review=current_review(conn,duplicate))
        notice_id = notice_id or requested_notice_id or uuid4().hex
        image_id = prior['image_id'] if prior else ''
        benefits_image_id = prior['benefits_image_id'] if prior and not remove_benefits_image else ''
        artwork = media.info(conn,image_id)
        if regenerate and artwork and artwork['state'] in {'queued','processing'}:
            raise HTTPException(409,'공고 이미지를 만들고 있어요. 완료 후 다시 시도해 주세요.')
        if cover := uploads.get('cover'):
            if not artwork or artwork['state'] != 'ready' or artwork['digest'] != cover.digest:
                image_id = media.store_upload(conn,identity['id'],notice_id,notice_title(role),'cover',cover)
                artwork = media.info(conn,image_id)
        elif standard and role and (regenerate or not image_id or role != previous_fields.get('role')
                                    and artwork and artwork['category'] != 'upload-cover'):
            category = 'health' if re.search(r'보건\s*관리|산업\s*간호|산업\s*보건|간호사|건강\s*관리',role) else title_category(role)
            image_id = media.queue(conn,identity['id'],notice_id,notice_title(role),category)
            artwork = media.info(conn,image_id)
        elif not role and (not artwork or artwork['category'] != 'upload-cover'):
            image_id,artwork = '',None
        if benefits := uploads.get('benefits'):
            prior_benefits = media.info(conn,benefits_image_id)
            if not prior_benefits or prior_benefits['digest'] != benefits.digest:
                benefits_image_id = media.store_upload(conn,identity['id'],notice_id,notice_title(role),'benefits',benefits)
        queue = review_ready and (not image_id or artwork and artwork['state']=='ready')
        if (prior and prior['digest']==digest and prior['image_id']==image_id and
                prior['benefits_image_id']==benefits_image_id and prior['role_proposals']==proposal_body and
                bool(prior['auto_publish'])==requested and
                (not queue or previous_review and previous_review['state']=='pending')):
            return render_notice(conn,prior,as_of,identity,issues,previous_review)
        now = store.timestamp()
        if prior:
            conn.execute("""UPDATE hr_recruitment_approval SET state='cancelled',decided_at=?
                            WHERE notice_id=? AND revision=? AND state='pending'""",(now,notice_id,revision))
            conn.execute('''UPDATE hr_recruitment_notice
                            SET fields=?,theme=?,design=?,image_id=?,benefits_image_id=?,auto_publish=?,revision=revision+1,
                                digest=?,updated_at=?,role_proposals=? WHERE id=?''',
                         (body,theme,design,image_id,benefits_image_id,int(requested),digest,now,proposal_body,notice_id))
        else:
            count = conn.execute('SELECT COUNT(*) FROM hr_recruitment_notice WHERE owner=?',(identity['id'],)).fetchone()[0]
            if count >= 100:
                raise HTTPException(409,'개인 시연 저장소의 채용공고 100건 한도에 도달했어요.')
            conn.execute('''INSERT INTO hr_recruitment_notice
                            (id,owner,fields,theme,design,image_id,benefits_image_id,status,auto_publish,revision,digest,
                             updated_at,published_at,role_proposals)
                            VALUES (?,?,?,?,?,?,?,'draft',?,1,?,?,NULL,?)''',
                         (notice_id,identity['id'],body,theme,design,image_id,benefits_image_id,int(requested),digest,now,proposal_body))
        row = find_owned(conn,identity,notice_id)
        if queue:
            request_review(conn,row,artwork)
        return render_notice(conn,row,as_of,identity,issues,current_review(conn,row))


def request_review(conn, row, artwork):
    snapshot = (row['image_id'],artwork['digest']) if row['image_id'] else None
    benefits = media.info(conn,row['benefits_image_id'])
    benefits_snapshot = (row['benefits_image_id'],benefits['digest']) if benefits else None
    digest = notice_digest(row['theme'],json.loads(row['fields']),row['design'],snapshot,benefits_snapshot)
    conn.execute('''INSERT INTO hr_recruitment_approval
                    (notice_id,revision,fields,theme,design,image_id,benefits_image_id,digest,state,requested_at)
                    VALUES (?,?,?,?,?,?,?,?,'pending',?)''',
                 (row['id'],row['revision'],row['fields'],row['theme'],row['design'],
                  row['image_id'],row['benefits_image_id'],digest,store.timestamp()))


def claim_image():
    with store.connection(write=True) as conn:
        ensure_schema(conn)
        return media.claim(conn)


def complete_image(image_id, image=None, failure=None):
    with store.connection(write=True) as conn:
        ensure_schema(conn)
        if not media.finish(conn,image_id,image,failure) or not image:
            return
        as_of = work.today()
        rows = conn.execute("""SELECT n.* FROM hr_recruitment_notice n JOIN accounts a ON a.id=n.owner
            WHERE n.image_id=? AND n.status='draft' AND n.auto_publish=1 AND a.username=? AND a.active=1
            AND NOT EXISTS (SELECT 1 FROM hr_recruitment_approval r WHERE r.notice_id=n.id AND r.revision=n.revision)
            """,(image_id,DEMO_AUTHOR)).fetchall()
        for row in rows:
            missing, issues = missing_information(json.loads(row['fields']),as_of)
            if not (missing or issues):
                request_review(conn,row,{'digest':image.digest})


async def image_worker():
    while True:
        try:
            job = await asyncio.to_thread(claim_image)
            if job is None:
                await asyncio.sleep(3)
                continue
            try:
                image = await asyncio.wait_for(media.generate(job),timeout=media.GENERATION_TIMEOUT)
            except (media.ArtworkError, TimeoutError) as reason:
                failure = str(reason) if isinstance(reason,media.ArtworkError) else 'timeout'
                LOGGER.warning('Recruitment image unavailable (%s)',failure)
                await asyncio.to_thread(complete_image,job['id'],failure=failure)
            except asyncio.CancelledError:
                await asyncio.to_thread(complete_image,job['id'],failure='interrupted')
                raise
            else:
                await asyncio.to_thread(complete_image,job['id'],image)
        except Exception as reason:
            LOGGER.warning('Recruitment image queue temporarily unavailable (%s)',type(reason).__name__)
            await asyncio.sleep(8)


def review_item(conn, notice_id):
    row = conn.execute(
        """SELECT n.*, o.username AS applicant, o.active AS applicant_active
           FROM hr_recruitment_notice n JOIN accounts o ON o.id=n.owner
           JOIN hr_recruitment_approval a ON a.notice_id=n.id AND a.revision=n.revision
           WHERE n.id=? AND a.state IN ('pending','approved','returned')""",
        (notice_id,),
    ).fetchone()
    if not row:
        raise HTTPException(404,'담당자 확인 요청을 찾지 못했어요.')
    return row


def review_view(conn, row, as_of, *, include_markup=True):
    return {**render_notice(conn,row,as_of,{'username':row['applicant']},review=current_review(conn,row),reviewer=True,
                            include_markup=include_markup),
            'applicant':row['applicant']}


def review_queue(as_of):
    with store.connection() as conn:
        ensure_schema(conn)
        rows = conn.execute(
            """SELECT n.*, o.username AS applicant
               FROM hr_recruitment_notice n JOIN accounts o ON o.id=n.owner
               JOIN hr_recruitment_approval a ON a.notice_id=n.id AND a.revision=n.revision
               WHERE a.state IN ('pending','approved','returned')
               ORDER BY a.state='pending' DESC,n.updated_at DESC LIMIT 100"""
        ).fetchall()
        return [review_view(conn,row,as_of,include_markup=False) for row in rows]


def review_notice(as_of, notice_id):
    with store.connection() as conn:
        ensure_schema(conn)
        return review_view(conn,review_item(conn,notice_id),as_of)


def decide_review(as_of, notice_id, revision, decision, reviewer, note='', *, publish_to_site=True):
    if decision not in {'approved','returned'}:
        raise HTTPException(422,'승인 또는 보완 요청을 선택해 주세요.')
    note = note.strip()
    if note:
        checked_values({'duties':note})
    if decision=='returned' and not note:
        raise HTTPException(422,'보완이 필요한 이유를 적어 주세요.')
    with store.connection(write=True) as conn:
        ensure_schema(conn)
        row = review_item(conn,notice_id)
        approval = current_review(conn,row)
        if row['revision']!=revision:
            raise HTTPException(409,'공고가 수정됐어요. 최신 확인 요청을 다시 열어 주세요.')
        if approval['state']==decision and (decision=='returned' or row['status']=='published' or not publish_to_site):
            return review_view(conn,row,as_of)
        if row['status']!='draft' or not (approval['state']=='pending' or
                                         approval['state']=='approved' and decision=='approved'):
            raise HTTPException(409,'이미 처리된 확인 요청이에요.')
        now = store.timestamp()
        if decision=='approved':
            if not row['applicant_active'] or not can_request_review({'username':row['applicant']}):
                raise HTTPException(403,'공고 요청 계정의 권한을 확인해 주세요.')
            clean, digest, design = approved_content(conn, approval)
            customized = bool(design.get('custom_recruitment'))
            if (row['fields']!=approval['fields'] or row['theme']!=approval['theme']
                    or row['design']!=approval['design']
                    or row['image_id']!=approval['image_id']
                    or row['benefits_image_id']!=approval['benefits_image_id']
                    or row['digest']!=notice_digest(approval['theme'],clean,approval['design'])
                    or approval['digest']!=digest):
                raise HTTPException(409,'미리보기와 승인할 공고 내용 또는 디자인이 달라졌어요.')
            missing, issues = missing_information(clean,as_of,customized=customized)
            if customized and (template := design.get('custom_template')):
                issues.extend(templates.layout_issues(templates.read(conn,template['code'],template['version']),clean))
            if missing or issues:
                raise HTTPException(422,' '.join([*missing,*issues]))
            if customized and not note and approval['state']=='pending' and (custom.warnings(clean) or clean.get('unmapped')):
                raise HTTPException(422,'검수 경고와 배치 확인이 필요한 문구에 대한 검토 의견을 적어 주세요.')
        if decision=='approved' and publish_to_site:
            duplicate = conn.execute("""SELECT 1 FROM hr_recruitment_notice
                WHERE owner=? AND digest=? AND status='published' AND id<>?""",(row['owner'],row['digest'],notice_id)).fetchone()
            if duplicate:
                raise HTTPException(409,'같은 내용의 공고가 이미 게시됐어요.')
            conn.execute("""UPDATE hr_recruitment_notice SET status='published',auto_publish=0,updated_at=?,published_at=?
                            WHERE id=?""",(now,now,notice_id))
        else:
            conn.execute("""UPDATE hr_recruitment_notice SET auto_publish=0,updated_at=?
                            WHERE id=?""",(now,notice_id))
        if approval['state']=='pending':
            conn.execute("""UPDATE hr_recruitment_approval SET state=?,decided_at=?,reviewer=?,note=?
                            WHERE notice_id=? AND revision=?""",(decision,now,reviewer,note,notice_id,revision))
        return review_view(conn,review_item(conn,notice_id),as_of)


def withdraw(identity, as_of, notice_id, revision):
    with store.connection(write=True) as conn:
        ensure_schema(conn)
        row = find_owned(conn,identity,notice_id)
        if not can_request_review(identity):
            raise HTTPException(403,'공고를 내릴 수 있는 계정으로 접속해 주세요.')
        if row['status']=='withdrawn':
            return render_notice(conn,row,as_of,identity)
        if row['status']!='published' or row['revision']!=revision:
            raise HTTPException(409,'게시 상태를 다시 확인해 주세요.')
        conn.execute("""UPDATE hr_recruitment_notice SET status='withdrawn',auto_publish=0,
                        revision=revision+1,updated_at=? WHERE id=?""",(store.timestamp(),notice_id))
        return render_notice(conn,find_owned(conn,identity,notice_id),as_of,identity)


def public_notices(as_of, notice_id=None):
    with store.connection() as conn:
        ensure_schema(conn)
        if notice_id:
            row = conn.execute("SELECT * FROM hr_recruitment_notice WHERE status='published' AND id=?",(notice_id,)).fetchone()
            if not row:
                raise HTTPException(404,'게시된 채용공고를 찾지 못했어요.')
            return render_notice(conn,row,as_of)
        rows = conn.execute("SELECT * FROM hr_recruitment_notice WHERE status='published' ORDER BY published_at DESC,rowid DESC LIMIT 100")
        return [render_notice(conn,row,as_of) for row in rows]


def image_bytes(notice_id, image_id, *, identity=None, reviewer=False, approved_only=False):
    with store.connection() as conn:
        ensure_schema(conn)
        if identity:
            row = find_owned(conn,identity,notice_id)
        elif reviewer:
            row = review_item(conn,notice_id)
            if approved_only and current_review(conn,row)['state']!='approved':
                raise HTTPException(404,'승인된 공고 이미지를 찾지 못했어요.')
        else:
            row = conn.execute("SELECT * FROM hr_recruitment_notice WHERE id=? AND status='published'",
                               (notice_id,)).fetchone()
        if not row or not identity and image_id not in {row['image_id'],row['benefits_image_id']}:
            raise HTTPException(404,'공고 이미지를 찾지 못했어요.')
        image = conn.execute("""SELECT data,mime,category FROM hr_recruitment_media
            WHERE id=? AND owner=? AND notice_id=? AND state='ready'""",(image_id,row['owner'],notice_id)).fetchone()
        if not image:
            raise HTTPException(404,'공고 이미지를 찾지 못했어요.')
        return image['data'],image['mime'],'benefits' if image['category']=='upload-benefits' else 'cover'
