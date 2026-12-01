"""Bounded, source-neutral retrieval hints for the live HR backend.

Only trusted search vocabulary is appended to the unchanged user question.
These hints never become answer evidence or broaden source eligibility.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
import unicodedata


VERSION = 'hr-live-retrieval-rules-20261120-v2'
MAX_QUERIES = 3


@dataclass(frozen=True)
class Topic:
    name: str
    question_pattern: str
    vocabulary: str
    heading_pattern: str
    source_title: str = ''
    source_text_pattern: str = ''


HONORARY_RETIREMENT_TIMING = Topic(
    'honorary_retirement_timing',
    r'(?:명예\s*퇴직|명퇴)(?:의)?\s*(?:시기|시점|일자|날짜|일정|퇴직일|정기일|'
    r'(?:은|이|도|을|는)?\s*(?:언제|몇\s*월|매월|매달))|(?:언제|몇\s*월)\s*(?:명예\s*퇴직|명퇴)',
    '취업규칙 퇴직 및 해임 시기 명예퇴직시기 정년퇴직',
    r'^제\s*\d+\s*조\s*\(?시기\)?(?:\s*<[^>]*>)?\s*$',
    '취업규칙', r'명예\s*퇴직\s*시기',
)


TOPICS = (
    HONORARY_RETIREMENT_TIMING,
    Topic('appointment', r'인사\s*발령|발령\s*(?:규정|종류|구분)|인사\s*이동|전보|전근',
          '인사관리지침 인사발령 발령일자 발령보고 인사관리규정 보직의 원칙',
          r'인사발령|발령일자|발령보고|보직의?\s*원칙'),
    Topic('appointment_date', r'발령\s*(?:일자|일은|일을|날짜|시기)|발령.{0,30}(?:인계|인수)',
          '인사관리지침 발령일자 보직 이동 사무인계인수 기간', r'발령일자', '인사관리지침'),
    Topic('appointment_report', r'발령.{0,30}(?:보고|통보)|발령서.{0,20}(?:제출|며칠|기한)',
          '인사관리지침 발령보고 사업소 본사 발령서 보고', r'발령보고', '인사관리지침'),
    Topic('personnel_transfer', r'전보|전근|인사\s*이동|정기\s*이동',
          '인사관리지침 정기이동 수시이동 이동', r'^제\s*13\s*조\s+이동\s*$', '인사관리지침'),
    Topic('working_hours', r'통상\s*근무|(?:하루|한\s*주|주당).{0,15}(?:몇\s*시간|근무|일해)|근무\s*시간',
          '취업규칙 통상근무자 실근무시간 근무시간', r'통상근무|근무시간'),
    Topic('private_outing', r'외출|사적\s*외출|개인\s*볼일|잠깐\s*(?:나가|나갔)|근무.{0,20}(?:나가|나갔다|밖에)',
          '취업규칙 사적외출 근무장소 이탈 허용 목적', r'사적외출|외출|근무장소'),
    Topic('handover', r'인수\s*인계|사무\s*인계|후임자.{0,20}(?:인계|넘겨)|(?:뭘|무엇).{0,10}인계',
          '취업규칙 사무인계 후임자 인계 내용', r'사무인계|인계'),
    Topic('reinstatement', r'복직|휴직.{0,20}(?:돌아|끝나기)',
          '인사관리규정 복직 복직원 조기복직 제출 기간', r'복직'),
    Topic('education_assignment', r'교육.{0,20}(?:발령|누가)|(?:사내외|사내|사외).{0,10}교육|(?i:e러닝)|이러닝',
          '인재개발 교육 발령 사내교육 사외교육 이러닝', r'교육발령|교육\s*발령|발령'),
    Topic('promotion', r'승진|승격',
          '인사관리지침 승진 지원 중복지원 일반 심사 특별', r'승진|승격'),
    Topic('resignation', r'사직|회사.{0,10}그만두|퇴직.{0,15}(?:절차|바로|사직)',
          '취업규칙 퇴직 사직원 제출 승인 통보', r'퇴직|사직'),
    Topic('nonregular_contract', r'(?:비정규|기간제|계약직).{0,30}(?:재계약|계약서|다시\s*써)|재계약.{0,25}근로계약서',
          '비정규직관리규정 재계약 근로계약서 서면 작성', r'근로계약서|재계약|근로계약'),
    Topic('nonregular_severance', r'(?:비정규|기간제|계약직).{0,60}퇴직금|퇴직금.{0,30}(?:비정규|기간제|계약직)',
          '비정규직관리규정 퇴직금 계속근로 계약갱신', r'퇴직금|퇴직급여'),
    Topic('leave_permission', r'(?:휴가|연차|병가).{0,30}(?:허가|승인|신청|미리|사전)|(?:허가|승인|신청).{0,20}(?:휴가|연차)',
          '취업규칙 휴가의 허가 사전 신청', r'휴가의?\s*허가|휴가\s*신청'),
    Topic('sick_leave_evidence', r'(?:병가|질병휴가).{0,35}(?:진단|증빙|서류|제출)|(?:진단서|증빙).{0,25}(?:병가|질병휴가)',
          '취업규칙 질병휴가 진단서 제출 증빙', r'질병휴가|병가'),
    Topic('sick_leave', r'병가|질병\s*휴가',
          '취업규칙 질병휴가 기간 허가', r'질병휴가|병가'),
    Topic('annual_leave', r'연차|연가',
          '취업규칙 연차유급휴가 발생 일수 출근율 근속 가산', r'연차유급휴가'),
    Topic('payday', r'(?:급여|월급|보수|임금).{0,30}(?:언제|며칠|몇\s*일|지급일|입금일|날짜|휴일|토요일)|(?:지급일|입금일).{0,20}(?:급여|월급|보수|임금)',
          '직원 보수 지급일 휴일 토요일', r'지급일'),
    Topic('break_time', r'휴게|휴식\s*시간|쉬는\s*시간|점심\s*시간',
          '취업규칙 휴게시간 변경', r'^제\s*\d+\s*조(?:의\s*\d+)?\s+휴게시간(?:\s*<[^>]*>)?\s*$'),
    Topic('recruitment', r'채용|공개\s*경쟁|제한\s*경쟁|공채',
          '인사관리규정 채용원칙 공개경쟁시험 제한경쟁 가족 우대', r'채용원칙|채용의?\s*원칙'),
    Topic('bullying_training', r'괴롭힘.{0,20}(?:교육|예방)|(?:교육|예방).{0,20}괴롭힘',
          '취업규칙 직장 내 괴롭힘 예방교육', r'괴롭힘\s*예방교육'),
    Topic('appraisal_period', r'(?:평정|근무\s*평가).{0,30}(?:언제|시기|기간|다르게)|(?:언제|시기|기간).{0,20}평정',
          '인사관리규정 근무평정 평정시기 평정기간', r'평정시기|평정기간'),
    Topic('appraisal_actor', r'(?:평정|근무\s*평가).{0,25}(?:누가|평정자|단위)|평정자|평정단위',
          '인사관리지침 근무평정 평정자 평정단위', r'평정자|평정단위'),
    Topic('appraisal', r'근무\s*평정|근무\s*평가|파견.{0,15}평정',
          '인사관리규정 인사관리지침 근무평정 평정시기 평정기간 평정자 평정단위', r'근무평정|평정시기|평정기간|평정자|평정단위|평정등급'),
    Topic('retirement_application',
          r'(?:명예\s*퇴직|명퇴)(?=.{0,45}(?:신청|접수|제출))(?=.{0,65}(?:거쳐|거치|경유|제출처|접수처|누구에게|어디에))',
          '인사관리규정 명예퇴직 신청 소속 처장 사업소장 경유 본사 인사담당부서장',
          r'명예퇴직\s*신청'),
    Topic('retirement_decision', r'명예\s*퇴직.{0,35}(?:누가|정하|정해|결정|제외|대상)|(?:명퇴).{0,20}(?:결정|제외|대상)',
          '인사관리규정 명예퇴직자 결정 대상 제외 심의', r'명예퇴직자\s*결정|명예퇴직\s*대상|대상자\s*결정'),
    Topic('retirement', r'명예\s*퇴직',
          '인사관리규정 명예퇴직 대상 결정 심의 신청 제외', r'명예퇴직|명예\s*퇴직'),
)


def normalize(question):
    return re.sub(r'\s+', ' ', re.sub(r'[\u200b-\u200d\ufeff]', '', unicodedata.normalize('NFKC', question))).strip()


def compares_retirement_dates(question: str) -> bool:
    text = normalize(question)
    return bool(re.search(HONORARY_RETIREMENT_TIMING.question_pattern, text)
                and re.search(r'정년\s*퇴직', text)
                and re.search(r'처럼|같|비교|차이|동일|고정', text)
                and not re.search(r'\d{4}\s*년|올해|내년|신청|자격|대상|수당|보상|퇴직금|내가|제\s+퇴직|그리고|이어서', text))


def retrieval_plan(question):
    if not isinstance(question, str) or not 2 <= len(question.strip()) <= 500:
        raise ValueError('INVALID_HR_RETRIEVAL_QUESTION')
    q = normalize(question)
    matched = [topic for topic in TOPICS if re.search(topic.question_pattern, q)]
    if any(topic.name in {'education_assignment', 'reinstatement', 'promotion'} for topic in matched):
        matched = [topic for topic in matched if topic.name not in
                   {'appointment', 'appointment_date', 'appointment_report', 'personnel_transfer'}]
    if any(topic.name in {'appointment_date', 'appointment_report', 'personnel_transfer'} for topic in matched):
        matched = [topic for topic in matched if topic.name != 'appointment']
    # "During working hours" qualifies an outing; it is not itself a request
    # for daily/weekly work duration. Keep a genuinely requested duration facet.
    if (any(topic.name == 'private_outing' for topic in matched)
            and not re.search(r'통상\s*근무|근로\s*시간|몇\s*시간|주당|한\s*주|하루.{0,10}(?:근무|일해)', q)):
        matched = [topic for topic in matched if topic.name != 'working_hours']
    # Evidence-specific wording already contains the broader sick-leave topic.
    if any(topic.name == 'sick_leave_evidence' for topic in matched):
        matched = [topic for topic in matched if topic.name != 'sick_leave']
        if not re.search(r'허가|승인|미리|사전', q):
            matched = [topic for topic in matched if topic.name != 'leave_permission']
    # Permission questions use that directly relevant article before annual counts.
    if any(topic.name == 'leave_permission' for topic in matched) and not re.search(r'일수|며칠|몇\s*(?:일|개)|발생|가산|근속', q):
        matched = [topic for topic in matched if topic.name != 'annual_leave']
    if any(topic.name == 'nonregular_severance' for topic in matched):
        matched = [topic for topic in matched if topic.name != 'nonregular_contract']
    if any(topic.name.startswith('appraisal_') for topic in matched):
        matched = [topic for topic in matched if topic.name != 'appraisal']
    if any(topic.name in {'retirement_application', 'retirement_decision', HONORARY_RETIREMENT_TIMING.name} for topic in matched):
        matched = [topic for topic in matched if topic.name != 'retirement']
    selected = matched[:MAX_QUERIES-1]
    queries = [question]
    for topic in selected:
        candidate = question + '\n검색 보조어: ' + topic.vocabulary
        if len(candidate) <= 500 and candidate not in queries:
            queries.append(candidate)
    return dict(version=VERSION, question_sha256=hashlib.sha256(question.encode()).hexdigest(),
                original_question_preserved=True, queries=queries,
                topics=[topic.name for topic in selected],
                strategy='original_plus_bounded_code_vocabulary',
                llm_planner_calls=0, independent_subquestion_answers=False)


def _topic_objects(trace):
    names=set(trace['topics'])
    return [topic for topic in TOPICS if topic.name in names]


def _heading(row):
    return row.get('section', '').rsplit(' > ', 1)[-1]


def _matches(row, topics):
    from .hr_evidence import title_key

    return any(re.search(topic.heading_pattern, _heading(row))
               and (not topic.source_title or title_key(row.get('title', '')) == topic.source_title)
               and (not topic.source_text_pattern or re.search(topic.source_text_pattern, row['text']))
               for topic in topics)


def _promotion_target_grade(question, topics):
    if not any(topic.name == 'promotion' for topic in topics):
        return None
    match = re.search(r'(\d+)\s*직급(?:으로|에의|에|의)?\s*(?:승진|승격)', question)
    return match[1] if match else None


def _promotion_heading_matches(row, grade):
    return bool(grade and re.search(r'(?<!\d)'+re.escape(grade)+
                r'\s*직급(?:으로|에의|에|의)?\s*(?:승진|승격)', _heading(row)))


def _unrequested_narrow_title(row, question):
    if re.search(r'비교|각각|차이|모든|전체', question):
        return False
    title=row.get('title','')
    for pattern in (r'단시간|시간제', r'비정규|기간제|계약직', r'청원경찰|경비인력', r'임원'):
        if re.search(pattern,title) and not re.search(pattern,question):
            return True
    grade=re.search(r'(\d+)\s*직급',title)
    return bool(grade and not re.search(re.escape(grade[1])+r'\s*직급',question))


def supplement(question, original_hits, limit=5, semantic_plan=None):
    """Add known-topic candidates without authorizing the expanded query.

    ``original_hits`` is the existing original/validated-intent search result.
    Ambiguous follow-ups stay on that path. These hints call only the lower
    level retrievers; calling public ``search`` here would recurse. They never
    select answer text, change source eligibility or add client DTO fields.
    """
    from . import hr_evidence

    if '검색 보조어:' in question:
        return original_hits  # An experiment/subquery must not expand again.
    trace=retrieval_plan(question)
    topics=_topic_objects(trace)
    if not topics:
        return original_hits
    guarded=semantic_plan.guarded_question(question) if semantic_plan is not None else question
    queries=[guarded+'\n검색 보조어: '+topic.vocabulary for topic in topics]
    queries=[q for q in dict.fromkeys(queries) if len(q)<=500][:MAX_QUERIES-1]
    if not queries:
        return original_hits
    if hr_evidence.PRIVATE.search(guarded):
        raise ValueError('개인정보나 키를 제외하고 일반적인 업무 질문만 입력해 주세요.')
    allowed={row['id']:row for row in hr_evidence.corpus()[0]
             if hr_evidence.query_source_allowed(guarded,row)}
    if not allowed:
        return []
    scores={}
    candidates={}
    originals=[]
    original_scores={}

    def add(rows,weight,initial=False):
        for position,row in enumerate(rows,1):
            sid=row['id']
            if sid not in allowed:
                continue
            # Canonical corpus records win over copies returned by a retriever.
            candidates[sid]=allowed[sid]
            scores[sid]=scores.get(sid,0.0)+weight/(10+position)
            if initial and sid not in originals:
                originals.append(sid)
                original_scores[sid]=row.get('score',scores[sid])

    add(original_hits,1.0,True)
    for query in queries:
        add(hr_evidence._base_search(query,5),1.2)
    # A title-and-content-bound rule can be ranked below a broad operating
    # guideline when its article has only a generic heading such as '시기'.
    exact_topics = [topic for topic in topics if topic.source_title]
    exact = [sid for sid, row in allowed.items() if _matches(row, exact_topics)]
    companions = []
    if exact and re.search(r'정년\s*퇴직', guarded):
        for sid in exact:
            rule = allowed[sid]
            references = {hr_evidence.article_key(ref) for ref in re.findall(
                r'제\s*\d+\s*조(?:\s*의\s*\d+)?\s*(?:의\s*규정에|에)\s*따른\s*퇴직\s*시기', rule['text'])}
            companions.extend(other for other, row in allowed.items()
                if row['title'] == rule['title'] and row['version'] == rule['version']
                and re.search(r'정년\s*퇴직', _heading(row))
                and hr_evidence.article_key(_heading(row)) in references)
    for sid in exact+companions:
        candidates.setdefault(sid, allowed[sid])
        scores.setdefault(sid, 0.01)
    for query in queries:
        for row in hr_evidence.lexical_search(query,None):
            sid=row['id']
            if sid in allowed and _matches(allowed[sid],topics):
                if sid not in candidates:
                    candidates[sid]=allowed[sid]
                    scores[sid]=0.01
                if sum(_matches(row,topics) for row in candidates.values())>=6:
                    break
    ranking=sorted(candidates,key=lambda sid:(-scores[sid],sid))
    anchors=[sid for sid in ranking if _matches(candidates[sid],topics)]
    target=_promotion_target_grade(question,topics)
    targets=[sid for sid in ranking if _promotion_heading_matches(candidates[sid],target)]
    priority = list(dict.fromkeys(exact+targets))
    anchors=priority+[sid for sid in anchors if sid not in priority]
    general=[sid for sid in anchors if not _unrequested_narrow_title(candidates[sid],guarded)]
    if general:
        # A known general rule takes precedence over an unrequested dedicated
        # title. Exclude it from fillers too, so it cannot silently re-enter.
        excluded={sid for sid in ranking if _unrequested_narrow_title(candidates[sid],guarded)}
        anchors=[sid for sid in anchors if sid not in excluded]
        ranking=[sid for sid in ranking if sid not in excluded]
        originals=[sid for sid in originals if sid not in excluded]
    if anchors:
        # Heading anchors add priority, not an exclusive heading allowlist.
        # Retain strong original/semantic results about other query facets.
        explicit_articles={hr_evidence.article_key(m) for m in re.findall(
            r'제\s*\d+\s*조(?:\s*의\s*\d+)?',question)}
        explicit=[sid for sid in originals if
                  hr_evidence.title_key(candidates[sid]['title']) in hr_evidence.title_key(question)
                  and hr_evidence.article_key(_heading(candidates[sid])) in explicit_articles]
        ordered=explicit+exact+companions+anchors[:1]+originals[:2]+anchors[1:]+ranking
    else:
        ordered=originals+ranking
    selected=list(dict.fromkeys(ordered))[:max(1,min(limit,5))]
    return [dict(candidates[sid],score=original_scores.get(sid,round(scores[sid],7))) for sid in selected]


