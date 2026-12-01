"""Immutable HTML form versions for the customized recruitment workflow."""
import re
from html import escape
from html.parser import HTMLParser

from fastapi import HTTPException

from . import hr_form_fill, hr_recruitment_custom as custom, hr_work_store as store


CODE = r'[a-z0-9][a-z0-9_-]{1,31}'
TEMPLATE_LINE = re.compile(r'^\s*(?:공고\s*서식|채용\s*서식|서식)\s*[:：]\s*(기본|' + CODE + r')(?:@([1-9]\d{0,5}))?\s*$')
MAX_HTML = 80000
SCHEMA = '''CREATE TABLE IF NOT EXISTS hr_recruitment_template (
    code TEXT NOT NULL, version INTEGER NOT NULL, name TEXT NOT NULL, markup TEXT NOT NULL,
    created_at TEXT NOT NULL, registered_by TEXT NOT NULL, PRIMARY KEY (code,version))'''
COMMON_SLOTS = {
    'title':'title','companyName':'company','company':'introduction','period':'period','start':'start','end':'end',
    'method':'apply','steps':'steps','benefits':'benefits','notes':'notes','contact':'contact','documents':'documents',
    'screeningResult':'screening_result','screeningNotice':'screening_notice','interview':'interview',
    'interviewNotice':'interview_notice','onboarding':'onboarding',
}
JOB_SLOTS = {
    'role':'role','department':'department','count':'headcount','duties':'duties','requirements':'requirements',
    'preferred':'preferred','employment':'employment','salary':'pay','hours':'hours','location':'location',
    'career':'career','education':'education','workdays':'workdays','transport':'transport',
}
SLOT = re.compile(r'{{\s*([A-Za-z][A-Za-z0-9]*)\s*}}')
JOBS_START = '{{#jobs}}'
JOBS_END = '{{/jobs}}'
REQUIRED_COMMON = {'title','companyName','method','steps'}
REQUIRED_JOB = {'role','count','duties','requirements','employment','salary','hours','location'}
TAGS = set('main article section header footer div span p strong b em i u s small br hr ul ol li dl dt dd font center '
           'blockquote pre code sup sub h1 h2 h3 h4 h5 h6 table thead tbody tfoot tr td th caption colgroup col '
           'img style figure figcaption'.split())
VOID = {'br','hr','col','img'}
WRAPPERS = {'html','head','body','a'}
ATTRS = {'class','style','id','lang','dir','width','height','align','valign','cellpadding','cellspacing',
         'colspan','rowspan','scope','alt','role','title','color','face','size','bgcolor'}
ASSET = re.compile(r'data:image/(?:png|jpeg|webp);base64,[A-Za-z0-9+/]+={0,2}\Z')
UNSAFE_STYLE = re.compile(r'[\\<>]|url\s*\(|image-set\s*\(|@import|@font-face|expression\s*\(|behavior\s*:|javascript:',re.I)


def selection(prompt):
    parts = prompt.splitlines()
    candidate_lines = [custom.EDIT_PREFIX.sub('',parts[0]),*parts[1:]] if parts else parts
    selected = [(index,match) for index,part in enumerate(candidate_lines) if (match := TEMPLATE_LINE.fullmatch(part))]
    if not selected:
        if re.search(r'^\s*(?:공고\s*서식|채용\s*서식|서식)\s*[:：]','\n'.join(candidate_lines),re.M):
            raise HTTPException(422,'공고 서식의 코드를 확인해 주세요. 예: 공고 서식: ktcs-hr@1')
        return prompt, None
    if len(selected)!=1:
        raise HTTPException(422,'한 공고에는 서식 하나를 선택해 주세요.')
    index, match = selected[0]
    del parts[index]
    if match[1]=='기본' and match[2]:
        raise HTTPException(422,'기본 서식은 버전 번호 없이 선택해 주세요.')
    return '\n'.join(parts), (match[1],int(match[2]) if match[2] else None)


class StaticMarkup(HTMLParser):
    def __init__(self, mapping):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.stylesheet = False
        self.title = False
        self.mapping = mapping
        self.hits = dict.fromkeys(mapping,0)
        self.mapping_pattern = re.compile('|'.join(re.escape(value) for value in sorted(mapping,key=len,reverse=True))) if mapping else None

    def handle_starttag(self, tag, attributes):
        if tag in {'meta','title'} | WRAPPERS:
            self.title = tag=='title' or self.title
            return
        if tag not in TAGS:
            raise HTTPException(422,'지원하지 않는 HTML 요소가 있어요. 표, 텍스트, 인라인 스타일을 포함한 정적인 양식을 올려 주세요.')
        cleaned = []
        for name,value in attributes:
            if value is None:
                continue
            if name=='src' and tag=='img' and ASSET.fullmatch(value):
                cleaned.append((name,value))
            elif name in ATTRS and '{{' not in value and (name!='style' or not UNSAFE_STYLE.search(re.sub(r'/\*.*?\*/','',value,flags=re.S))):
                cleaned.append((name,value))
        if tag=='img' and not any(name=='src' for name,_ in cleaned):
            raise HTTPException(422,'이미지는 HTML에 포함된 PNG, JPG 또는 WebP만 사용할 수 있어요.')
        self.stylesheet = tag=='style' or self.stylesheet
        self.parts.append(f'<{tag}'+''.join(f' {name}="{escape(value,quote=True)}"' for name,value in cleaned)+'>')

    def handle_endtag(self, tag):
        if tag=='title':
            self.title = False
        if tag in TAGS-VOID:
            self.parts.append(f'</{tag}>')
        if tag=='style':
            self.stylesheet = False

    def handle_startendtag(self, tag, attributes):
        self.handle_starttag(tag,attributes)
        self.handle_endtag(tag)

    def handle_data(self, data):
        if self.title:
            return
        if self.stylesheet:
            if UNSAFE_STYLE.search(re.sub(r'/\*.*?\*/','',data,flags=re.S)) or '{{' in data:
                raise HTTPException(422,'스타일시트의 외부 파일이나 실행 코드를 지워 주세요.')
            self.parts.append(data)
            return
        if self.mapping_pattern:
            def mapped(match):
                old = match[0]
                self.hits[old] += 1
                return '{{'+self.mapping[old]+'}}'
            data = self.mapping_pattern.sub(mapped,data)
        self.parts.append(escape(data,quote=False))


def compile_markup(source, mapping):
    mapping = {key:value.strip() for key,value in mapping.items()}
    if (not source.strip() or len(source)>MAX_HTML or mapping.keys()-(COMMON_SLOTS.keys() | JOB_SLOTS.keys())
            or any(not v or len(v)>250 or '{{' in v for v in mapping.values()) or len(set(mapping.values()))!=len(mapping)):
        raise HTTPException(422,'HTML 양식과 기존 문구를 연결한 변수를 확인해 주세요.')
    parser = StaticMarkup({value:key for key,value in mapping.items()})
    try:
        parser.feed(source)
        parser.close()
    except (AssertionError,ValueError):
        raise HTTPException(422,'올린 파일의 HTML 구조를 확인해 주세요.') from None
    if any(count!=1 for count in parser.hits.values()):
        raise HTTPException(422,'매핑할 원본 문구는 HTML 본문에 하나씩 있어야 해요.')
    markup = ''.join(parser.parts).strip()
    common = set(SLOT.findall(markup))
    jobs = common
    if JOBS_START in markup or JOBS_END in markup:
        first, start, rest = markup.partition(JOBS_START)
        body, end, last = rest.partition(JOBS_END)
        if not start or not end or JOBS_START in rest or JOBS_END in first+last:
            raise HTTPException(422,'복수 직무 영역은 {{#jobs}}와 {{/jobs}} 사이에 한 번만 작성해 주세요.')
        jobs, common = set(SLOT.findall(body)), set(SLOT.findall(first+last))
        if common & JOB_SLOTS.keys():
            raise HTTPException(422,'직무별 변수는 복수 직무 영역에 넣어 주세요.')
    if (jobs | common)-(COMMON_SLOTS.keys() | JOB_SLOTS.keys()):
        raise HTTPException(422,'채용공고 양식에서 지원하지 않는 변수가 있어요.')
    missing = (REQUIRED_COMMON-common) | (REQUIRED_JOB-jobs)
    if not ({'period','end'} & common):
        missing.add('period')
    if missing:
        variables = ', '.join('{{'+key+'}}' for key in sorted(missing))
        raise HTTPException(422,'양식에 필요한 변수 '+variables)
    if '{{' in SLOT.sub('',markup.replace(JOBS_START,'').replace(JOBS_END,'')):
        raise HTTPException(422,'양식 변수의 괄호를 확인해 주세요.')
    if len(markup)>MAX_HTML:
        raise HTTPException(422,'편집할 HTML 양식은 8만 자 이내로 올려 주세요.')
    return markup


def list_versions(*, latest_only=True):
    with store.connection() as conn:
        conn.execute(SCHEMA)
        where = '''WHERE version=(SELECT MAX(t.version) FROM hr_recruitment_template t WHERE t.code=f.code)''' if latest_only else ''
        rows = conn.execute(f'''SELECT code,version,name,created_at,registered_by FROM hr_recruitment_template f
            {where} ORDER BY code,version DESC''')
        return [dict(row) for row in rows]


def register(code, name, source, mapping, actor):
    if not re.fullmatch(CODE,code) or not name.strip():
        raise HTTPException(422,'서식 코드와 이름을 확인해 주세요.')
    name = name.strip()
    hr_form_fill.checked_text(name)
    markup = compile_markup(source,mapping)
    with store.connection(write=True) as conn:
        conn.execute(SCHEMA)
        existing = conn.execute('''SELECT * FROM hr_recruitment_template WHERE code=? ORDER BY version DESC LIMIT 1''',(code,)).fetchone()
        if existing and existing['name']==name and existing['markup']==markup:
            return {key:existing[key] for key in ('code','version','name','created_at','registered_by')}
        info = dict(code=code,version=(existing['version']+1 if existing else 1),name=name,
                    created_at=store.timestamp(),registered_by=actor)
        conn.execute('''INSERT INTO hr_recruitment_template(code,version,name,created_at,registered_by,markup)
            VALUES(:code,:version,:name,:created_at,:registered_by,:markup)''',{**info,'markup':markup})
    return info


def read(conn, code, version):
    conn.execute(SCHEMA)
    if version is None:
        row = conn.execute('SELECT * FROM hr_recruitment_template WHERE code=? ORDER BY version DESC LIMIT 1',(code,)).fetchone()
    else:
        row = conn.execute('SELECT * FROM hr_recruitment_template WHERE code=? AND version=?',(code,version)).fetchone()
    if row is None:
        raise HTTPException(422,'등록된 공고 서식과 버전을 확인해 주세요.')
    return row


def reference(row):
    return {key:row[key] for key in ('code','version','name')}


def layout_issues(row, values):
    if row and custom.job_count(values)>1 and JOBS_START not in row['markup']:
        return ['이 서식은 한 직무만 표시할 수 있어요. 복수 직무 서식이나 기본 서식을 선택해 주세요.']
    return []


def render(row, values):
    common = {slot:values.get(key,'') for slot,key in COMMON_SLOTS.items()}
    first, last = common['start'], common['end']
    common['period'] = first+' ~ '+last if first and last else last+'까지' if last else first

    def job(number):
        fields = {slot:values.get(custom.job_key(number,key),'') for slot,key in JOB_SLOTS.items()}
        fields['count'] += '명' if fields['count'] else ''
        return fields

    def fill(markup, fields):
        return SLOT.sub(lambda match:escape(fields.get(match[1],'')).replace('\n','<br>'),markup)

    markup = row['markup']
    if JOBS_START not in markup:
        return fill(markup,{**common,**job(1)})
    first, rest = markup.split(JOBS_START,1)
    middle, last = rest.split(JOBS_END,1)
    return fill(first,common)+''.join(fill(middle,{**common,**job(i)})
        for i in range(1,custom.job_count(values)+1))+fill(last,common)
