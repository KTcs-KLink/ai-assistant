"""Bounded, source-checked public FAQ cache. Never cache personal DB answers."""
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time

from . import hr_evidence, hr_preflight, hr_prompts, hr_faq_prose

VERSION = 'hr-source-answer-cache-20261117-v2'
METHOD = 'CACHED_SOURCE_ANSWER'
VALIDATION = 'CACHED_SOURCE_RECHECKED_NO_MODEL_NOT_HUMAN_APPROVAL'
TTL = 86400
POPULAR_AFTER = 3
CAPACITY = 100
FAQ = (
    dict(id='payday', question='정기 급여 지급일은 언제인가요?', title='연봉및복리후생관리규정', heading='제17조 지급일',
         aliases=['급여 지급일은 언제인가요?', '직원 급여는 매월 언제 지급하나요?', '월급은 언제 나오나요?', '급여는 언제 지급되나요?']),
    dict(id='sick_evidence', question='병가 때 진단서는 언제 제출해야 하나요?', title='취업규칙', heading='제30조의2 질병휴가',
         aliases=['병가 증빙은 언제 필요한가요?', '병가 진단서는 언제 필요한가요?']),
    dict(id='work_break', question='업무 사정으로 휴게시간을 바꿀 수 있나요?', title='취업규칙', heading='제20조 휴게시간',
         aliases=['휴게시간 변경 규정은 무엇인가요?']),
    dict(id='leave_permission', question='휴가는 미리 허가받아야 하나요?', title='취업규칙', heading='제32조 휴가의 허가',
         aliases=['휴가는 사전에 허가받아야 하나요?']),
)
SOURCE_FIELDS = ('id','title','section','text','sha256','source_file_sha256','version','company','employee_scope',
    'review_status','human_approved','effective_status','ktcs_applicable','answer_eligible','review_only',
    'source_mapping_verified','source_role','source_context')
TRUSTED_METHODS = {
    'SOURCE_EXTRACTED_FACTS': 'SOURCE_EXTRACTED_DAY_AND_EXCEPTION_NOT_HUMAN_APPROVAL',
    'CURATED_ORIGINAL_ARTICLE': 'CURATED_FAQ_ORIGINAL_ARTICLE_CODE_CHECKED',
    hr_faq_prose.METHOD: hr_faq_prose.VALIDATION,
}
PERSONAL = re.compile(r'\d|계산|환산|산출|잔여|명세서|실수령|입금|오늘|이번|내일|어제|현재|실시간|우리\s*회사|ktcs|ktis|사번|직원번호|연락처|계좌|개인|사용내역|조회|(?:(?:^|\s)(?:내|제|저|나|본인)(?:\s|의|가|는|에게))|(?:내|제)(?:연차|급여|수당)|[가-힣]{2,4}(?:님|씨|의)\s*(?:연차|급여|수당)', re.I)


def enabled():
    return os.getenv('KLINK_HR_INTEGRATED') == '1'


def normalized(question):
    return re.sub(r'[!?！？。.~]+$', '', hr_preflight.normalize(question)).strip()


def descriptor(question):
    if not enabled() or hr_preflight.decide(question) or not 2 <= len(question) <= 500:
        return None
    value = normalized(question)
    for item in FAQ:
        if value in {normalized(q) for q in [item['question'], *item['aliases']]}:
            return hashlib.sha256(('faq:'+item['id']).encode()).hexdigest(), item
    if len(question) > 200 or PERSONAL.search(question) or not hr_evidence.is_hr_question(question):
        return None
    return hashlib.sha256(value.encode()).hexdigest(), None


def context_safe(question, context):
    spec = descriptor(question)
    if not spec:
        return False
    history = (context or {}).get('history', [])
    if not history:
        return True
    # Curated questions name their complete public topic. A prior personal,
    # employment, date or company condition must still go through normal routing.
    if spec[1]:
        return not any(PERSONAL.search(turn['question']) or re.search(
            r'비정규|계약직|기간제|임원|파견|단시간|교대|직급|비교|대신|아니라', turn['question']) for turn in history)
    return all(descriptor(turn['question']) and descriptor(turn['question'])[0] == spec[0] for turn in history)


def sources():
    return {row['id']:row for row in hr_evidence.corpus()[0]}


def scope():
    from . import hr_live_data
    stamps = hr_live_data.fingerprint() if os.getenv('KLINK_HR_LIVE_561') == '1' else []
    data = dict(version=VERSION, company='KEPCO', prompts=hr_prompts.metadata(),
        code=os.getenv('KLINK_LIVE_CODE_SHA'), manifest=os.getenv('KLINK_UNIFIED_DATA_SHA'),
        profile=os.getenv('KLINK_UNIFIED_PROFILE'), scope=os.getenv('KLINK_HR_SOURCE_SCOPE'), stamps=stamps)
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def source_view(row):
    return {key:deepcopy(row[key]) for key in SOURCE_FIELDS if key in row}


def candidate(answer):
    if not isinstance(answer, dict):
        return False
    method = answer.get('answer_method')
    if not isinstance(method, str) or method not in TRUSTED_METHODS:
        return False
    if (answer.get('company') != 'KEPCO' or answer.get('human_approved') is not False or
        answer.get('ktcs_applicable') is not False or answer.get('employee_data_sent') is not False or
        answer.get('status') != 'answered' or not answer.get('paragraphs') or
        answer.get('missing_information') or answer.get('generated_text_withheld') or answer.get('partial_verified_text') or
        answer.get('condition_review_required') or answer.get('validation') != TRUSTED_METHODS[method] or
        not isinstance(answer.get('sources'), list) or not answer['sources'] or
        not isinstance(answer.get('paragraphs'), list)):
        return False
    return True


def checked_payload(question, answer, allowed):
    from . import hr_answer
    if not candidate(answer):
        return None
    selected = []
    for row in answer.get('sources', []):
        if not isinstance(row, dict):
            return None
        current = allowed.get(row.get('id'))
        if (not current or source_view(current) != source_view(row) or current.get('company') != 'KEPCO' or
            current.get('human_approved') is not False or current.get('ktcs_applicable') is not False or
            current.get('answer_eligible') is not True or current.get('review_only') is not False or
            current.get('source_mapping_verified') is not True or
            hashlib.sha256(current['text'].encode()).hexdigest() != current['sha256'] or
            not hr_evidence.query_source_allowed(question, current)):
            return None
        selected.append(current)
    if not selected or len(selected) > 5 or len({s['id'] for s in selected}) != len(selected):
        return None
    if answer['answer_method'] == hr_faq_prose.METHOD:
        spec = descriptor(question)
        expected = hr_faq_prose.draft(spec[1]['id'], selected[0]) if spec and spec[1] and len(selected) == 1 else None
        if not expected or any(not isinstance(p, dict) for p in answer['paragraphs']):
            return None
        if [p.get('text') for p in answer['paragraphs']] != [p['text'] for p in expected['paragraphs']]:
            return None
    if answer['answer_method'] == 'CURATED_ORIGINAL_ARTICLE' and any(
        not isinstance(p, dict) or not any(p.get('text') == row['text'] for row in selected)
        for p in answer['paragraphs']
    ):
        return None
    if hr_evidence.ambiguous_versions(question, selected):
        return None
    draft, conditions = hr_answer.finalize(hr_answer.Draft(status='answered', paragraphs=answer['paragraphs'], missing_information=[]), selected, question)
    if draft.status != 'answered' or conditions.get('partial_verified_text') or conditions.get('condition_review_required'):
        return None
    # No original questions, model prompts/receipts, session IDs or retrieval
    # traces are persisted. Only final public prose and current allowed sources.
    return dict(company='KEPCO', human_approved=False, ktcs_applicable=False, employee_data_sent=False,
        **draft.model_dump(), **conditions, sources=[source_view(s) for s in selected],
        quote_method='APPLICATION_RECONSTRUCTED_ORIGINAL_SPANS_NO_GENERATED_QUOTES',
        answer_method=answer.get('answer_method', 'VERIFIED_SOURCE_ANSWER'), validation=answer['validation'])


class AnswerCache:
    def __init__(self, path=None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock

    @contextmanager
    def connect(self):
        filename=('hr-reviewed-answer-cache-20261119.sqlite3' if os.getenv('KLINK_HR_REVIEW_EXPANSION')=='1'
                  else 'hr-domain-answer-cache-20261119.sqlite3' if os.getenv('KLINK_HR_DOMAIN_CONNECTION')=='1' else 'hr-answer-cache.sqlite3')
        path = self.path or Path(os.getenv('KLINK_DATA_DIR', Path(__file__).parent/'.data'))/filename
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path, timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            connection.executescript('''
                CREATE TABLE IF NOT EXISTS frequency(key TEXT PRIMARY KEY, count INTEGER NOT NULL, last_seen REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS answers(scope TEXT NOT NULL,key TEXT NOT NULL,body TEXT NOT NULL,
                    created REAL NOT NULL,expires REAL NOT NULL,curated_id TEXT,PRIMARY KEY(scope,key));
            ''')
            yield connection
            connection.commit()
        finally:
            connection.close()

    def observe(self, question, context=None):
        if not context_safe(question, context):
            return 0
        key = descriptor(question)[0]; now = self.clock()
        with self.connect() as db:
            db.execute('DELETE FROM frequency WHERE last_seen<?', (now-30*TTL,))
            db.execute('INSERT INTO frequency VALUES(?,1,?) ON CONFLICT(key) DO UPDATE SET count=count+1,last_seen=excluded.last_seen', (key,now))
            db.execute('DELETE FROM frequency WHERE key IN (SELECT key FROM frequency ORDER BY last_seen DESC LIMIT -1 OFFSET 10000)')
            return db.execute('SELECT count FROM frequency WHERE key=?', (key,)).fetchone()[0]

    def remember(self, question, answer, context=None):
        if not context_safe(question, context) or not candidate(answer):
            return False
        payload = checked_payload(question, answer, sources())
        if payload is None:
            return False
        key, curated = descriptor(question); now = self.clock(); identity = scope()
        with self.connect() as db:
            db.execute('DELETE FROM answers WHERE expires<=? OR scope!=?', (now,identity))
            db.execute('INSERT OR REPLACE INTO answers VALUES(?,?,?,?,?,?)',
                (identity,key,json.dumps(payload, ensure_ascii=False),now,now+TTL,curated['id'] if curated else None))
            db.execute('DELETE FROM answers WHERE rowid IN (SELECT a.rowid FROM answers a LEFT JOIN frequency f ON f.key=a.key ORDER BY coalesce(f.count,0) DESC,a.created DESC LIMIT -1 OFFSET ?)', (CAPACITY,))
        return True

    def seed(self, question):
        spec = descriptor(question)
        if not spec or not spec[1]:
            return False
        item = spec[1]
        selected = [s for s in sources().values() if hr_evidence.title_key(s['title']) == item['title'] and
            re.sub(r'\s*<[^>]+>', '', hr_evidence.section_heading(s['section'])).strip() == item['heading']]
        if len(selected) != 1 or not 8 <= len(selected[0]['text']) <= 3500:
            return False
        row = selected[0]
        answer = hr_faq_prose.draft(item['id'],row)
        return self.remember(question, answer) if answer else False

    def lookup(self, question, context=None):
        if not context_safe(question, context):
            return None
        key, curated = descriptor(question); identity = scope(); now = self.clock()
        def load():
            with self.connect() as db:
                return db.execute('SELECT a.*,coalesce(f.count,0) AS frequency FROM answers a LEFT JOIN frequency f ON f.key=a.key WHERE a.scope=? AND a.key=? AND a.expires>?', (identity,key,now)).fetchone()
        row = load()
        if row is None and curated and self.seed(question):
            row = load()
        if row is None or (not curated and row['frequency']+1 < POPULAR_AFTER):
            return None
        saved = json.loads(row['body'])
        payload = checked_payload(question, saved, sources())
        if payload is None:
            return None
        return dict(**{k:v for k,v in payload.items() if k not in {'answer_method','validation'}},
            answer_method=METHOD, validation=VALIDATION, provider_calls=[],
            notice='한전 공개 참고 규정에 근거한 저장 답변입니다. KTcs 적용·현행성·사람의 최종 승인은 별도 확인이 필요합니다.',
            cache=dict(hit=True,version=VERSION,key_sha256=key,scope_sha256=identity,
                origin_method=payload['answer_method'],created_at=row['created'],expires_at=row['expires'],
                frequency=row['frequency']+1,model_api_calls=0,source_rechecked=True,
                match='curated_alias' if curated else 'normalized_exact'))

    def catalog(self):
        from . import hr_answer
        items = []
        for item in FAQ:
            try:
                hit = self.lookup(item['question']) if enabled() else None
            except (OSError, ValueError, KeyError, sqlite3.Error, hr_answer.AnswerUnavailable):
                hit = None
            items.append(dict(id=item['id'],question=item['question'],ready=hit is not None,
                frequency=max(0, hit['cache']['frequency']-1) if hit else 0))
        return dict(version=VERSION,ttl_seconds=TTL,popular_after=POPULAR_AFTER,capacity=CAPACITY,
            items=sorted(items,key=lambda row:-row['frequency']),
            frequency_basis='THIS_LOCAL_SERVICE_INCLUDING_DEMOS_NOT_COMPANY_WIDE_STATISTICS',
            question_text_storage='CURATED_QUESTIONS_ONLY_AUTOMATIC_ENTRIES_USE_HASHES')


CACHE = AnswerCache()
