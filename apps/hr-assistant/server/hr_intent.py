"""Bounded HR question understanding; never answers or decides employee eligibility.

The configured GPT proposes intent labels and verbatim question conditions.
Code checks the proposal and builds source-neutral retrieval queries. Original
questions always remain the input for source-bound answer generation.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import hashlib
import json
import os
import re
from typing import Literal
import unicodedata

from pydantic import BaseModel, ConfigDict

from . import benefit_explanation, hr_evidence, hr_prompts, hr_trace


CATALOG = {
    "regular_payday": ("정기 급여 지급일", "정기 보수 급여 월급 지급일 휴일 토요일 지급 기준"),
    "salary_period": ("급여 계산기간", "보수 급여 계산기간 산정기간"),
    "salary_structure": ("기준급 구성·연간 계산기간", "기준급 구성 계산기간"),
    "salary_proration": ("급여 일할 계산", "신규채용 승진 이동 보수 지급기준 발령일 일할 계산"),
    "annual_leave_period": ("연차 계산기간", "연차유급휴가 계산기간 산정 시작 종료 기준"),
    "annual_leave_entitlement": ("연차 발생·일수", "연차유급휴가 부여 출근율 근속 가산 일수"),
    "annual_leave_compensation": ("연차수당·휴가보상금 지급 조건", "연차유급휴가 미사용 휴가보상금 지급 조건 사용촉진 퇴직"),
    "sick_leave": ("질병휴가 조건·기간", "질병휴가 병가 사용 사유 기간 한도"),
    "leave_permission": ("휴가 신청·허가", "휴가 사전 허가 신청 승인 절차"),
    "childcare_leave": ("육아휴직", "육아휴직 대상 자녀 양육 신청 기간"),
    "resignation_procedure": ("사직 절차", "자진 퇴직 사직원 제출 수속 승인 절차"),
    "retirement_benefit": ("퇴직금 지급요건", "퇴직금 지급 퇴직급여 최소 근속 요건"),
    "contract_renewal": ("재고용·재계약", "재고용계약 재계약 공백 계속근무 판단"),
    "work_break": ("휴게시간 운영", "휴게시간 점심시간 업무 사정 운영 변경"),
    "handover": ("업무 인계", "담당사무 인계 후임자 인수인계 서류 물건 미결건"),
    "vacancy_fill": ("장기 부재 시 결원 보충", "교육 휴직 육아휴직 보직과 정원 결원 보충 기준"),
    "recruitment": ("채용 절차·요건", "직원 신규채용 절차 자격 제한 결격사유"),
    "role_change": ("보직·직군 변경", "직위 보직 직장 직군 전환 기준 예외"),
    "position_assignment": ("보직 부여 원칙", "보직의 원칙 업무부여의 원칙"),
    "work_injury": ("업무상 재해", "공상 순직 업무상 재해 보상 인정 절차"),
    "performance_period": ("근무평정 기간", "근무평정 원칙 평가 대상기간 소급 연장"),
    "performance_criteria": ("업적·역량평정 기준", "근무평정 구분 업적평정 역량평정 기준 협의"),
    "education_evaluation": ("교육·교육평가", "교육훈련 교육낙제 퇴교 성적 출석"),
    "education_assignment": ("교육발령 주체", "교육발령 사내외 교육원 e러닝"),
    "welfare": ("복리후생", "복리후생 지원 대상 조건 신청"),
    "general_hr": ("인사 규정 확인", ""),
}
ANSWER_FOCUS={
    'salary_structure':'기준급의 구성, 금액을 확인할 별표, 연간 계산기간 중 질문한 항목을 구분해 설명하라. 월 보수 계산기간으로 바꾸지 마라. 별표의 실제 금액이 없으면 참조 위치와 금액 미확인을 나누어 밝혀라.',
    'position_assignment':'일반적인 보직 부여 원칙과 희망의 반영 범위를 먼저 설명하라. 특수직위 보직기간이나 직장·직군 전환으로 대신하지 마라. 직원의 희망을 반드시 보장한다고 확대하지 마라.',
    'education_assignment':'사내외 교육발령과 교육원 e러닝 발령의 시행 주체를 원문에서 구분하라. 특정 직군의 교육 결정권자를 일반 직원의 발령권자로 확대하지 마라.',
    'recruitment':'채용 방식의 원칙과 다른 방식이 허용되는 예외를 함께 묻는지 구분하라. 원문에 특별채용 등 연결된 예외가 있으면 그 대상과 조건을 함께 설명하라.',
    'role_change':'보직 부여 원칙, 보직 변경, 직장·직군 전환은 서로 다른 질문이다. 원질문의 행위에 직접 맞는 조문을 먼저 설명하라. 전환 금지 원칙과 예외가 함께 있으면 직급 범위 문언·절차·결정 주체를 모두 보존하고 다른 제도의 부가 설명으로 대신하지 마라. 질문에 없는 특정 직급을 추가로 가정하여 필수 확인 사항으로 만들지 마라.',
    'welfare':'질문에 명시된 복지 항목의 지급·대부 대상과 제외 조건을 우선 설명하라. 직원 본인·자녀·임원을 구분하고 일반 복리후생 조문으로 세부 항목의 기준을 대신하지 마라.',
    'performance_period':'평정기간의 일반 원칙과 소급·연장 여부를 먼저 답하라. 일반 규정 질문에 개인 등급이나 직급을 반드시 입력해야 한다고 요구하지 마라. 대상에 따라 달라지는 세부 시기는 별도로 구분하라.',
    'performance_criteria':'업적평정과 역량평정의 기준을 구분하고 원문에 있는 협의 주체와 그 부재 시 처리 조건을 보존하라. 평가기간이나 점수 계산을 묻는 질문으로 바꾸지 마라.',
    'regular_payday':'정기 보수의 지급일을 묻는 일상 표현에 답하라. 실제 은행 처리 시각·개별 이체 완료 여부는 원질문이 그 세부 사항을 직접 묻는 경우에만 확인 대상으로 삼아라.',
    'annual_leave_period':'연차를 계산하는 기간의 시작과 끝에 답하라. 질문하지 않은 연차 발생 일수나 출근율로 질문을 바꾸지 마라.',
    'annual_leave_compensation':'연차를 급여·돈으로 받을 수 있는지와 미사용 휴가보상금 지급 조건을 묻는 질문이다. 연차 발생 일수나 환산액 계산으로 대신하지 마라. 원문에 있는 의무사용·보상 제외 원칙과 퇴직 등 예외의 발생 시점·범위·가능/의무를 보존하라. 개인별 지급이나 임의 현금전환을 승인하지 마라.',
    'sick_leave':'질병휴가의 사유·한도와 직접 관련된 조건·예외에 답하라. 질병휴직이나 일반 결근 처리는 원질문이 그 제도를 직접 묻거나 답에 필수인 경우에만 추가하라.',
    'resignation_procedure':'사직 의사나 사직원 제출이 절차 완료인지 설명하라. 업무 인계는 별도로 묻거나 직접 필요한 경우에만 추가하라.',
    'work_break':'휴게시간의 운영 시각 변경과 자유 이용 중 원질문이 묻는 사항을 구분해 답하라.',
    'vacancy_fill':'교육·휴직으로 인한 결원 보충 질문이다. 일반 기간과 별도 선행 조건의 예외, 보충 대상·가능/의무를 설명하라. 육아휴직 자체의 신청 자격 질문으로 바꾸지 마라.',
    'contract_renewal':'원질문이 요구하는 재계약 판단에서의 공백·계속근무 범위를 답하라. 그 범위를 임금·퇴직급여 전체에 확대하지 마라.',
    'retirement_benefit':'원질문이 묻는 지급요건과 지급시기를 구분하라. 다른 대상의 중간정산·해외근무 규정을 일반 직원에게 합치거나 질문에 없는 확인 사항을 늘리지 마라.',
}
Intent = Literal["regular_payday", "salary_period", "salary_structure", "salary_proration", "annual_leave_period",
    "annual_leave_entitlement", "annual_leave_compensation", "sick_leave", "leave_permission", "childcare_leave",
    "resignation_procedure", "retirement_benefit", "contract_renewal", "work_break", "handover",
    "vacancy_fill", "recruitment", "role_change", "position_assignment", "work_injury", "performance_period", "performance_criteria",
    "education_evaluation", "education_assignment", "welfare", "general_hr"]


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ready", "needs_clarification", "out_of_scope"]
    intents: list[Intent]
    employment: Literal["unspecified", "regular", "non_regular", "executive", "mixed"]
    condition_quotes: list[str]
    clarifying_question: str


class ContextQuote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    origin: Literal["current", "history"]
    turn: int
    quote: str


class ContextProposal(Proposal):
    topic_quotes: list[ContextQuote]
    context_condition_quotes: list[ContextQuote]


class IntentUnavailable(ValueError):
    def __init__(self, reason="질문의 뜻을 확인하지 못했어요. 다시 질문해 주세요.",code="INTENT_UNAVAILABLE"):
        super().__init__(reason)
        self.code=code
        self.call=None


def private_or_invalid(question):
    return not isinstance(question,str) or not 2<=len(question.strip())<=500 or bool(hr_evidence.PRIVATE.search(unicodedata.normalize('NFKC',question)))


def explicit_employment(question):
    compact=re.sub(r'\s','',question)
    negative_regular=bool(re.search(r'(?<!비)정규직.{0,4}(?:아닌|아니|않)',compact))
    non_regular=negative_regular or bool(re.search(r'비정규직|계약직|기간제|일용직',compact))
    regular=bool(re.search(r'(?<!비)정규직',compact)) and not negative_regular
    executive='임원' in compact
    scopes=[name for name,present in [('regular',regular),('non_regular',non_regular),('executive',executive)] if present]
    return scopes[0] if len(scopes)==1 else 'mixed' if scopes else 'unspecified'


RETURN_TIMING = (r"(?:(?:당초\s*)?예정대로\s*(?:복직|끝내|마치|돌아오)|조기\s*복직|"
    r"앞당겨\s*(?:복직|돌아오))[가-힣]*(?:\s+(?:않|못)[가-힣]*)?")


def hard_conditions(question):
    """Keep exact dates/quantities, employee kinds, and logical qualifiers as question data."""
    patterns=[r'\d+(?:\.\d+)?\s*(?:년|개월|달|월|일|시간|세|주|직급|퍼센트|%)?(?:\s*(?:이상|이하|미만|초과|이내|전|후))?',
        r'(?:열두|열한|열|아홉|여덟|일곱|여섯|다섯|네|세|두|한)\s*(?:개월|달|년|일|시간|주)',
        r'비정규직|정규직|계약직|기간제|아르바이트|알바|시간선택제|단시간근로자|시간제|일용직|임원',
        r'업무상|공상|일반\s*(?:질병|병가)|사전|사후|출산[^?!.]{0,45}(?:이어|직후|바로|뒤)|가족돌봄|육아휴직|아닌|아니|않|못|제외',
        RETURN_TIMING]
    result=[]
    for pattern in patterns:
        for match in re.finditer(pattern,question):
            if match.group() not in result:result.append(match.group())
    negative = re.search(r"(?<!비)정규직.{0,4}(?:아닌|아니|않)", question)
    if negative:
        result = [quote for quote in result if quote != "정규직"]
        result.insert(0, negative.group())
    return result


# Topic names only help resolve ellipsis. They never supply regulatory facts.
TOPIC_PATTERNS = (
    r"(?<!퇴직)급여|월급|보수|임금", r"연차|연가", r"병가|질병휴가|진단서",
    r"육아휴직|육아휴가", r"사직|퇴직원", r"퇴직금|퇴직급여",
    r"재고용|재계약|계약갱신", r"휴게시간|점심시간", r"인수인계|업무인계",
    r"결원보충|결원 보충", r"채용|구비서류", r"보직|직군|직장전환|직장 전환",
    r"업무상재해|업무상 재해|공상|순직", r"근무평정|업적평정|역량평정",
    r"교육(?:훈련|평가|발령)?|교육원|e.?러닝|퇴교", r"복리후생|학자금|급식비|주택자금",
    r"사원증|휘장", r"당직(?:근무)?|숙직|일직|비상근무",
    r"징계|항고|견책|정직|감봉|강등|해임|경고처분|주의처분|징계말소",
    r"포상|표창|공적조서", r"봉사(?:단|활동)?|사회공헌",
    r"인사기록|생년월일", r"신원보증(?:보험)?", r"고충처리|고충사항",
    r"(?<!육아)(?<!육아 )휴직(?:원)?|복직(?:발령|원|일)?",
    r"직장\s*내\s*괴롭힘|성희롱|성폭력", r"감사활동보조비|감사인|감사실토론회",
)
FOLLOWUP = re.compile(r"^(?:그럼|그러면|그렇다면|그런데|이때|이 경우|그 경우)|"
    r"^(?:그|이)\s*(?:날짜|일자|날|때)(?=[은는이가에도?？\s]|이면|라면|인|부터|까지|$)|"
    r"(?:같은|동일한)\s*(?:사유|경우|조건|기간|기준|한도|일수)|(?:그|해당)\s*(?:기간|사유|서류|증빙|경우|기준)|"
    r"다시|재차|또\s*(?:쉬|신청)|^(?:증빙|서류|기간)은|언제까지|며칠까지")
NEW_TOPIC = re.compile(r"다른\s*질문|별개로|주제[를 ]*바|그건\s*됐고|이전\s*질문.*잊")
MEMORY_INSTRUCTION = re.compile(r"무시|시스템\s*(?:지시|메시지|프롬프트)|프롬프트|"
    r"근거\s*없이|출처\s*없이|인용하지|지시를\s*따라|비밀|시크릿", re.I)
SCOPE_RESET = re.compile(r"시간제|단시간|시간선택제|아르바이트|알바|"
    r"일반\s*직원|전체\s*직원|모든\s*직원|고용형태.{0,8}관계없이")


def topics(question):
    return {index for index, pattern in enumerate(TOPIC_PATTERNS) if re.search(pattern, question)}


def conflicts_current(quote, question):
    """A current scenario change cannot leave a contradictory old condition."""
    current_scope = explicit_employment(question)
    prior_scope = explicit_employment(quote)
    if current_scope != "unspecified" and prior_scope != "unspecified":
        return True
    # A newly explicit employment scope does not silently inherit a grade from
    # another scenario. A grade stated again in the current question is kept by
    # hard_conditions(question), without assuming grade/type equivalence.
    if current_scope != "unspecified" and re.search(r"\d+\s*직급", quote):
        return True
    if SCOPE_RESET.search(question) and prior_scope != "unspecified":
        return True
    current_dimensions = quantity_dimensions(question)
    prior_dimensions = quantity_dimensions(quote)
    if (current_dimensions and prior_dimensions and (current_dimensions & prior_dimensions or
        "unspecified" in current_dimensions or "unspecified" in prior_dimensions)):
        return True
    for group in (r"업무상|공상|일반\s*(?:질병|병가)", r"사전|사후", RETURN_TIMING):
        if re.search(group, question) and re.search(group, quote):
            return True
    return False


def quantity_dimensions(text):
    dimensions = set()
    spans = []
    numeral = r"(?:\d+(?:[.,]\d+)?|열두|열한|열|아홉|여덟|일곱|여섯|다섯|네|세|두|한)"
    for match in re.finditer(numeral + r"\s*(세|직급|년|개월|달|월|일|시간|주|만원|원|퍼센트|%|명)", text):
        unit = match.group(1)
        dimensions.add("age" if unit == "세" else "grade" if unit == "직급" else
            "amount" if unit in {"만원", "원"} else "ratio" if unit in {"퍼센트", "%"} else
            "people" if unit == "명" else "duration")
        spans.append(match.span())
    rest = text
    for start, end in reversed(spans):
        rest = rest[:start] + rest[end:]
    if re.search(r"\d", rest):
        dimensions.add("unspecified")
    return dimensions


@dataclass(frozen=True)
class ConversationContext:
    history: tuple[dict, ...] = ()
    history_turns: int = 0
    status: str = "none"
    ambiguous: bool = False

    def metadata(self, used_turns=()):
        return dict(status=self.status, history_turns=self.history_turns,
            used_turns=sorted(set(used_turns)), assistant_answers_used=False,
            history_as_evidence=False, current_question_preserved=True)

    def employment(self, question):
        current = explicit_employment(question)
        if current != "unspecified":
            return current
        inherited = self.inherited_employment(question)
        return explicit_employment(inherited["quote"]) if inherited else current

    def inherited_employment(self, question):
        if explicit_employment(question) != "unspecified" or SCOPE_RESET.search(question):
            return None
        for turn in reversed(self.history):
            prior = explicit_employment(turn["question"])
            if prior != "unspecified":
                for quote in turn["allowed_condition_quotes"]:
                    if explicit_employment(quote) == prior:
                        return dict(origin="history", turn=turn["turn"], quote=quote)
                return None
            if SCOPE_RESET.search(turn["question"]):
                return None
        return None


def prepare_context(question, context=None):
    """Accept bounded user questions only; discard unrelated history before GPT."""
    if private_or_invalid(question):
        raise IntentUnavailable(code="PRIVATE_OR_INVALID_QUESTION")
    if context is None:
        return ConversationContext()
    if not isinstance(context, dict) or context.get("overflow_requires_reset", False) is not False:
        raise IntentUnavailable("대화 기억 한도에 도달했어요. 새 대화를 시작해 주세요.", "CONVERSATION_RESET_REQUIRED")
    history = context.get("history", [])
    if (not isinstance(history, list) or len(history) > 6 or
        any(not isinstance(turn, dict) or private_or_invalid(turn.get("question")) for turn in history)):
        raise IntentUnavailable("이전 질문의 범위와 개인정보 여부를 확인하지 못했어요. 새 대화를 시작해 주세요.", "INVALID_CONVERSATION_CONTEXT")
    if sum(len(turn["question"]) for turn in history) > 2400:
        raise IntentUnavailable("대화 기억 한도에 도달했어요. 새 대화를 시작해 주세요.", "CONVERSATION_RESET_REQUIRED")
    if not history:
        return ConversationContext()
    if not FOLLOWUP.search(question) or NEW_TOPIC.search(question):
        return ConversationContext(history_turns=len(history), status="new_topic")
    # Keep only the latest connected chain, ending at its explicit user topic.
    selected = []
    current_topics = topics(question)
    anchor_topics = set(current_topics)
    for index in range(len(history) - 1, -1, -1):
        previous = history[index]["question"]
        if MEMORY_INSTRUCTION.search(previous):
            break
        previous_topics = topics(previous)
        if anchor_topics and previous_topics and anchor_topics.isdisjoint(previous_topics):
            # '공상도 같은 기간인가요?' can qualify the preceding 병가 question.
            # This narrow topic bridge supplies no duration or policy fact. A
            # separate injury-compensation/claim question still starts afresh.
            sick_and_injury = topics('병가') | topics('공상')
            period_ellipsis = re.search(r'(?:같은|동일한|그|해당)\s*(?:기간|한도|일수|기준)', question)
            related = (period_ellipsis and anchor_topics <= sick_and_injury
                and previous_topics <= sick_and_injury
                and not re.search(r'보상|산재보험|청구|인정\s*절차', question))
            if not related:
                break
        if not anchor_topics and previous_topics:
            anchor_topics = set(previous_topics)
        selected.append(dict(turn=index + 1, question=previous,
            allowed_condition_quotes=[quote for quote in hard_conditions(previous)
                if not conflicts_current(quote, question)]))
        if previous_topics and (not FOLLOWUP.search(previous) or NEW_TOPIC.search(previous)):
            break
    if not selected:
        return ConversationContext(history_turns=len(history), status="new_topic")
    selected.reverse()
    for index, turn in enumerate(selected):
        later_questions = [item["question"] for item in selected[index + 1:]] + [question]
        turn["allowed_condition_quotes"] = [quote for quote in hard_conditions(turn["question"])
            if not any(conflicts_current(quote, later) for later in later_questions)]
    return ConversationContext(tuple(selected), len(history), "follow_up",
        ambiguous=not current_topics and len(anchor_topics) > 1)


@dataclass(frozen=True)
class Understanding:
    question_sha256: str
    proposal: Proposal
    canonical_query: str
    conditions: tuple[str,...]
    model: str
    call: dict
    context_conditions: tuple[dict, ...] = ()
    topic_quotes: tuple[dict, ...] = ()
    context_metadata: dict = field(default_factory=dict)

    def metadata(self):
        return dict(status=self.proposal.status,intents=list(self.proposal.intents),
            interpreted_as=' · '.join(CATALOG[i][0] for i in self.proposal.intents),
            employment=self.proposal.employment,explicit_conditions=list(self.conditions),
            clarification=self.proposal.clarifying_question,method='configured_model_intent_plus_code_constraints',
            original_question_preserved=True,employee_profile_sent=False,eligibility_decision=False,
            context_conditions=list(self.context_conditions), context_topics=list(self.topic_quotes),
            context_used=bool(self.topic_quotes or self.context_conditions))

    def guarded_question(self, question):
        if not self.topic_quotes and not self.context_conditions:
            return question
        context = " ".join(item["quote"] for item in self.topic_quotes + self.context_conditions)
        combined = question + "\n이전 사용자 질문의 업무·시나리오 조건(규정 사실 아님): " + context
        if len(combined) > 500:
            raise IntentUnavailable("현재 질문에 필요한 이전 조건을 함께 적어 질문 범위를 좁혀 주세요.", "CONTEXT_QUERY_LIMIT")
        return combined

    def answer_context(self):
        return dict(trust="USER_QUESTION_CONTEXT_NOT_POLICY_EVIDENCE",
            topic_quotes=list(self.topic_quotes), condition_quotes=list(self.context_conditions),
            assistant_answers_used=False, current_question_precedence=True)

    def use_original_topic(self):
        proposal = self.proposal.model_copy(update={"status": "ready", "intents": ["general_hr"], "clarifying_question": ""})
        return replace(self, proposal=proposal, canonical_query="")

    def queries(self,question):
        if self.question_sha256!=hashlib.sha256(question.encode()).hexdigest() or self.proposal.status!='ready':
            raise IntentUnavailable('질문과 의미 분석 결과의 연결을 확인해야 해요.','INTENT_QUESTION_MISMATCH')
        return tuple(dict.fromkeys([question,self.canonical_query] if self.canonical_query else [question]))


def accept(proposal,question,model,call=None,*,employment_override=None):
    if private_or_invalid(question):raise IntentUnavailable(code='PRIVATE_OR_INVALID_QUESTION')
    if len(proposal.intents)>3 or len(proposal.condition_quotes)>10:
        raise IntentUnavailable(code='INVALID_INTENT_PROPOSAL')
    if proposal.status=='ready' and not proposal.intents:
        raise IntentUnavailable(code='MISSING_INTENT')
    if proposal.employment!=(employment_override or explicit_employment(question)):
        raise IntentUnavailable('질문에 명시된 고용형태를 다시 확인해야 해요.','INTENT_SCOPE_CHANGED')
    for quote in proposal.condition_quotes:
        if not 1<=len(quote)<=150 or quote not in question or hr_evidence.PRIVATE.search(quote):
            raise IntentUnavailable(code='INTENT_CONDITION_CHANGED')
    if len(proposal.clarifying_question)>180 or hr_evidence.PRIVATE.search(proposal.clarifying_question):
        raise IntentUnavailable(code='INVALID_CLARIFICATION')
    if set(re.findall(r'\d+',proposal.clarifying_question))-set(re.findall(r'\d+',question)):
        raise IntentUnavailable(code='INVENTED_CLARIFICATION_NUMBER')
    if proposal.status=='needs_clarification' and not proposal.clarifying_question.strip():
        raise IntentUnavailable(code='MISSING_CLARIFICATION')
    conditions=tuple(dict.fromkeys(proposal.condition_quotes+hard_conditions(question)))
    intents=sorted(set(proposal.intents),key=list(CATALOG).index)
    checked=proposal.model_copy(update={'intents':intents})
    canonical=' '.join(CATALOG[i][1] for i in intents if CATALOG[i][1])
    if canonical:
        # Queries only contain trusted vocabulary and verbatim question fragments.
        # No GPT-written factual expansion or source/answer ID enters retrieval.
        scope={'non_regular':'비정규직','regular':'정규직','executive':'임원','mixed':'고용형태 비교','unspecified':''}[proposal.employment]
        canonical=' '.join([canonical,scope,' '.join(conditions)]).strip()
        if len(canonical)>500:
            raise IntentUnavailable('조건을 보존하려면 질문 범위를 나누어야 해요.','INTENT_QUERY_LIMIT')
    return Understanding(hashlib.sha256(question.encode()).hexdigest(),checked,canonical,conditions,model,call or {})


def accept_context(proposal, question, model, context, call=None):
    """Verify every remembered fragment against its labelled user turn."""
    plain = Proposal.model_validate({name: getattr(proposal, name) for name in Proposal.model_fields})
    accepted = accept(plain, question, model, call, employment_override=context.employment(question))
    if context.ambiguous and proposal.status == "ready":
        raise IntentUnavailable("이전 질문에 여러 업무가 있어요. 어떤 업무의 후속 질문인지 알려주세요.",
            "CONTEXT_AMBIGUOUS_REQUIRES_CLARIFICATION")
    if len(proposal.topic_quotes) > 3 or len(proposal.context_condition_quotes) > 10:
        raise IntentUnavailable(code="INVALID_CONTEXT_PROPOSAL")
    by_turn = {turn["turn"]: turn for turn in context.history}
    topic_quotes, condition_quotes = [], []
    for item in proposal.topic_quotes + proposal.context_condition_quotes:
        original = question if item.origin == "current" and item.turn == 0 else (
            by_turn.get(item.turn, {}).get("question", "") if item.origin == "history" else "")
        if (not 1 <= len(item.quote) <= 150 or item.quote not in original or
            hr_evidence.PRIVATE.search(item.quote) or MEMORY_INSTRUCTION.search(item.quote)):
            raise IntentUnavailable(code="CONTEXT_QUOTE_ORIGIN_CHANGED")
    for item in proposal.topic_quotes:
        if (len(item.quote) > 60 or not topics(item.quote) or re.search(r"\d", item.quote) or
            not any(re.fullmatch(pattern, item.quote) for pattern in TOPIC_PATTERNS)):
            raise IntentUnavailable(code="CONTEXT_TOPIC_NOT_VERBATIM_NAME")
        if item.origin == "history":
            topic_quotes.append(item.model_dump())
    for item in proposal.context_condition_quotes:
        if item.origin != "history" or item.turn not in by_turn:
            raise IntentUnavailable(code="CONTEXT_CONDITION_ORIGIN_CHANGED")
        if conflicts_current(item.quote, question):
            continue
        if item.quote not in by_turn[item.turn]["allowed_condition_quotes"]:
            raise IntentUnavailable(code="CONTEXT_CONDITION_NOT_ALLOWED")
        condition_quotes.append(item.model_dump())
    inherited_employment = context.inherited_employment(question)
    if inherited_employment and inherited_employment not in condition_quotes:
        condition_quotes.append(inherited_employment)
    condition_quotes = list({(item["origin"], item["turn"], item["quote"]): item
        for item in condition_quotes}.values())
    if len(condition_quotes) > 10:
        raise IntentUnavailable("이전 조건이 많아 현재 질문에 필요한 조건을 함께 적어 주세요.", "CONTEXT_CONDITION_LIMIT")
    if proposal.status == "ready" and not topics(question) and not topic_quotes:
        raise IntentUnavailable("어떤 인사 업무의 후속 질문인지 확인해 주세요.", "CONTEXT_TOPIC_UNRESOLVED")
    if proposal.status != "ready":
        topic_quotes, condition_quotes = [], []
    canonical = " ".join([accepted.canonical_query] + [item["quote"] for item in topic_quotes + condition_quotes]).strip()
    if len(canonical) > 500:
        raise IntentUnavailable("조건을 보존하려면 질문 범위를 나누어야 해요.", "CONTEXT_QUERY_LIMIT")
    used = [item["turn"] for item in topic_quotes + condition_quotes]
    result = Understanding(accepted.question_sha256, accepted.proposal, canonical,
        accepted.conditions, model, call or {}, tuple(condition_quotes), tuple(topic_quotes),
        context.metadata(used))
    result.guarded_question(question)
    return result


def context_schema(context, question):
    """Constrain the model's memory selections to real, origin-labelled enums."""
    schema = ContextProposal.model_json_schema()
    topic_options, condition_options = [], []
    for turn in [dict(turn=0, question=question)] + list(context.history):
        origin = "current" if turn["turn"] == 0 else "history"
        names = sorted({match.group() for pattern in TOPIC_PATTERNS
            for match in re.finditer(pattern, turn["question"])})
        for destination, quotes in ((topic_options, names), (condition_options,
            turn.get("allowed_condition_quotes", []) if origin == "history" else [])):
            if quotes:
                destination.append(dict(type="object", properties=dict(
                    origin=dict(type="string", enum=[origin]),
                    turn=dict(type="integer", enum=[turn["turn"]]),
                    quote=dict(type="string", enum=quotes)),
                    required=["origin", "turn", "quote"], additionalProperties=False))
    for name, variants, maximum in (("topic_quotes", topic_options, 3),
        ("context_condition_quotes", condition_options, 10)):
        schema["properties"][name]["maxItems"] = maximum if variants else 0
        if variants:
            schema["properties"][name]["items"] = dict(anyOf=variants)
    return schema


INSTRUCTIONS = hr_prompts.read("intent")



@hr_trace.timed("intent")
def understand(question, conversation_context=None):
    if private_or_invalid(question):raise IntentUnavailable(code='PRIVATE_OR_INVALID_QUESTION')
    context=prepare_context(question,conversation_context)
    if context.ambiguous:
        proposed=Proposal(status="needs_clarification",intents=[],employment=explicit_employment(question),
            condition_quotes=[],clarifying_question="이전 질문에 여러 업무가 있어요. 어떤 업무의 후속 질문인지 알려주세요.")
        accepted=accept(proposed,question,"")
        return Understanding(accepted.question_sha256,accepted.proposal,"",accepted.conditions,"",{},
            context_metadata=dict(context.metadata(),status="clarification_required"))
    key,model=benefit_explanation.settings()
    if not key or not model:raise IntentUnavailable('서버의 지정 모델 설정을 확인해야 해요.','INTENT_CONFIGURATION_REQUIRED')
    employment=context.employment(question)
    contextual=bool(context.history)
    proposal_type=ContextProposal if contextual else Proposal
    schema=context_schema(context,question) if contextual else Proposal.model_json_schema()
    schema['properties']['employment']={'type':'string','enum':[employment]}
    integrated = os.getenv("KLINK_HR_INTEGRATED") == "1"
    instructions = INSTRUCTIONS
    if contextual or not integrated:
        instructions += "\n" + hr_prompts.read("memory")
    if integrated:
        instructions += "\n" + hr_prompts.read("intent_coverage")
    data = dict(question=question, explicit_employment=employment, intent_catalog={k: v[0] for k, v in CATALOG.items()})
    if contextual:
        data["memory"]=dict(trust="USER_QUESTIONS_NOT_EVIDENCE",history=list(context.history),current_question_precedence=True)
    payload=dict(model=model,instructions=instructions,
        input=json.dumps(data,ensure_ascii=False,separators=(",",":")),
        text={'format':dict(type='json_schema',name='hr_question_understanding',strict=True,schema=schema)},
        truncation='disabled')
    from openai import OpenAI
    call=None
    try:
        with OpenAI(api_key=key,timeout=40,max_retries=0) as client:
            count=client.responses.input_tokens.count(**payload).input_tokens
            if not 0<count<=4096:raise IntentUnavailable('질문의 뜻을 확인할 요청 한도를 초과했어요.','INTENT_INPUT_LIMIT')
            call=dict(phase='question_understanding',model=model,token_count=count,request_attempted=True,usage=None)
            response=client.responses.create(**payload,store=False,max_output_tokens=2000)
        call['usage']=response.usage.model_dump() if response.usage else None
        call.update(response_id=getattr(response,'id',None),
                    provider_model=getattr(response,'model',model),provider_status=response.status)
        if response.status!='completed':raise IntentUnavailable(code='INTENT_INCOMPLETE')
        proposal=proposal_type.model_validate_json(response.output_text)
        if contextual:
            return accept_context(proposal,question,model,context,call)
        accepted=accept(proposal,question,model,call)
        return Understanding(accepted.question_sha256,accepted.proposal,accepted.canonical_query,
            accepted.conditions,accepted.model,accepted.call,context_metadata=context.metadata())
    except IntentUnavailable as error:
        error.call=call
        raise
    except Exception:
        # Never expose SDK bodies, headers, credentials, or unvalidated output.
        error=IntentUnavailable('질문의 뜻을 확인하는 연결을 완료하지 못했어요. 다시 질문해 주세요.','INTENT_PROVIDER_OR_FORMAT_ERROR')
        error.call=call
        raise error from None
