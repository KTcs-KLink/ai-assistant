"""Actual source-bound HR drafts; no employee profile, authorization decision, or conversation storage."""
from __future__ import annotations

import json
import os
import re
import unicodedata
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

try:
    from . import benefit_explanation, hr_evidence, hr_conditions, hr_prompts, hr_trace
except ImportError:
    import benefit_explanation, hr_evidence, hr_conditions, hr_prompts, hr_trace


class AnswerUnavailable(Exception):
    def __init__(self, message: str, code: str = "SOURCE_CHECK_FAILED"):
        super().__init__(message)
        self.code = code


NO_APPROVED_EVIDENCE = "연결된 인사 규정 원문에서 이 질문에 답할 충분한 근거를 확인하지 못했어요."
GROUNDED_SUMMARY_METHOD = "VERIFIED_SOURCE_SUMMARY"


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str
    quote: str


class Paragraph(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str
    citations: list[Citation]


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["answered", "needs_review"]
    paragraphs: list[Paragraph]
    missing_information: list[str]


class SpanCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str
    span_ids: list[str]


class SpanParagraph(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str
    citations: list[SpanCitation]


class SpanDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["answered", "needs_review"]
    paragraphs: list[SpanParagraph]
    missing_information: list[str]


class GroundedReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdict: Literal["supported", "unsupported", "incomplete", "insufficient"]


def source_spans(source: dict) -> list[dict]:
    text = source["text"]
    boundaries = [0]+[m.end() for m in re.finditer(r"\n(?=[ \t]*[①-⑳])", text)]+[len(text)]
    return [dict(id=f"S{index}", start=start, end=end, text=text[start:end])
        for index,(start,end) in enumerate(zip(boundaries,boundaries[1:])) if start<end]


def span_schema(sources):
    schema=SpanDraft.model_json_schema()
    variants=[]
    for source in sources:
        variants.append(dict(type='object',properties=dict(source_id=dict(type='string',enum=[source['id']]),
            span_ids=dict(type='array',items=dict(type='string',enum=[s['id'] for s in source_spans(source)]))),
            required=['source_id','span_ids'],additionalProperties=False))
    schema['$defs']['SpanCitation']={'anyOf':variants}
    return schema


def resolve_citations(references: list[SpanCitation], allowed: dict) -> list[Citation]:
    citations = []
    for ref in references:
        if ref.source_id not in allowed or not ref.span_ids or len(ref.span_ids)>24:
            raise AnswerUnavailable("허용된 원문 구간 번호가 아니에요.")
        for span_id in dict.fromkeys(ref.span_ids):
            span = allowed[ref.source_id].get(span_id)
            if span is None:
                raise AnswerUnavailable("허용된 원문 구간 번호가 아니에요.")
            citations.append(Citation(source_id=ref.source_id, quote=span["text"]))
    return citations


def resolve_spans(draft: SpanDraft, sources: list[dict]) -> Draft:
    allowed = {source["id"]:{span["id"]:span for span in source_spans(source)} for source in sources}
    paragraphs = [Paragraph(text=p.text,citations=resolve_citations(p.citations,allowed)) for p in draft.paragraphs]
    return Draft(status=draft.status,paragraphs=paragraphs,missing_information=draft.missing_information)


def compact_review_candidate(draft: Draft, source_packets: list[dict]) -> dict:
    """Replace duplicate quote text only when the full text already has an exact span."""
    span_ids = {(source["id"], span["text"]): span["id"]
                for source in source_packets for span in source["source_spans"]}
    candidate = draft.model_dump()
    for paragraph in candidate["paragraphs"]:
        for citation in paragraph["citations"]:
            span_id = span_ids.get((citation["source_id"], citation["quote"]))
            if span_id is not None:
                citation["span_id"] = span_id
                del citation["quote"]
    return candidate


def original_quote(quote: str, text: str) -> str:
    """Recover a unique original span after formatting-only transport differences.

    No fuzzy matching, spelling/punctuation/number changes, or synthesized quote.
    The returned value is always a contiguous substring of the original text.
    """
    if quote in text:
        return quote
    compact = "".join(char for char in quote if not char.isspace())
    if len(compact) >= 8:
        # A model sometimes omits editorial amendment-date notes between two
        # paragraphs. Only omit strictly date-only notes while locating the span;
        # restore every original character, including those notes, in the quote.
        editorial = list(re.finditer(r"<(?:개정|신설)\s*[\d\s.,]+>", text)) if "<" not in quote else []
        for skip_notes in (False, True):
            skipped = {i for note in editorial for i in range(note.start(), note.end())} if skip_notes else set()
            offsets = [i for i, char in enumerate(text) if not char.isspace() and i not in skipped]
            original = "".join(text[i] for i in offsets)
            if original.count(compact) == 1:
                start = original.index(compact)
                return text[offsets[start]:offsets[start + len(compact) - 1] + 1]
    raise AnswerUnavailable("허용된 원문과 인용이 일치하지 않아요.")


def consolidate_citations(paragraph: Paragraph, allowed: dict) -> None:
    """Preserve every quoted character while fitting the citation-count limit.

    Only validated, uniquely located spans of the same source can be combined.
    The result includes intervening original text; it never joins disjoint text
    into a synthetic quotation or removes a condition to fit the limit.
    """
    if len(paragraph.citations) <= 5:
        return
    grouped = {}
    for citation in paragraph.citations:
        if citation.source_id not in allowed:
            raise AnswerUnavailable("허용된 원문과 인용이 일치하지 않아요.")
        text = allowed[citation.source_id]["text"]
        quote = original_quote(citation.quote, text)
        if not 8 <= len(quote) <= 4000 or text.count(quote) != 1:
            raise AnswerUnavailable("인용 구간을 하나로 확인하지 못했어요.")
        start = text.index(quote)
        grouped.setdefault(citation.source_id, []).append((start, start+len(quote)))
    if len(grouped) > 5:
        raise AnswerUnavailable("문장별 근거가 부족해요.")
    citations = []
    for source_id, spans in grouped.items():
        start, end = min(s[0] for s in spans), max(s[1] for s in spans)
        quote = allowed[source_id]["text"][start:end]
        if len(quote) > 4000:
            raise AnswerUnavailable("필수 인용 범위가 너무 길어 질문을 나누어야 해요.")
        citations.append(Citation(source_id=source_id, quote=quote))
    paragraph.citations = citations


def restore_article_citations(paragraph: Paragraph, allowed: dict) -> None:
    """Add real context for mentioned articles already in the retrieved sources.

    An article missing from, or ambiguous within, the retrieved allowlist is
    never invented or silently approved. No gold labels or answer facts are
    used, and the generated prose is unchanged.
    """
    for ref in re.finditer(r"제\s*\d+\s*조(?:\s*의\s*\d+)?(?:\s*제\s*(\d+)\s*항)?", paragraph.text):
        key = hr_evidence.article_key(ref.group())
        candidates = [s for s in allowed.values()
            if hr_evidence.article_key(hr_evidence.section_heading(s.get("section", ""))) == key]
        prefix = hr_evidence.title_key(paragraph.text[:ref.start()])
        titles={hr_evidence.title_key(s.get('title','')) for s in allowed.values()}-set([''])
        named = [(prefix.rfind(title), title) for title in titles if title in prefix]
        if named:
            title = max(named)[1]
            candidates = [s for s in candidates if hr_evidence.title_key(s.get("title", "")) == title]
        if len(candidates) != 1:
            continue
        source = candidates[0]
        if any(c.source_id == source["id"] for c in paragraph.citations):
            continue
        quote = source["text"]
        if ref[1] and 1 <= int(ref[1]) <= 20:
            marker = chr(0x2460+int(ref[1])-1)
            if quote.count(marker) == 1:
                start = quote.index(marker)
                following = re.search(r"[①-⑳]", quote[start+1:])
                end = start+1+following.start() if following else len(quote)
                quote = quote[start:end]
        if 8 <= len(quote) <= 4000:
            paragraph.citations.append(Citation(source_id=source["id"], quote=quote))


def source_review_focus(question: str, sources: list[dict]) -> list[dict]:
    """Highlight source-derived clauses for the comparison pass, without gold.

    These are attention cues, not automatic relevance or semantic approval.
    Complete articles are still supplied; nothing is cut to fit this list.
    """
    expanded = question+" "+" ".join(alias for pattern,alias in hr_evidence.QUERY_ALIASES if re.search(pattern,question))
    terms = set(hr_evidence.tokens(expanded))-hr_evidence.STOPWORDS-{"규정","기준","자료","경우","직원","질문","확인"}
    focus = []
    for source in sources:
        for clause in re.split(r"\n(?=[①-⑳]|\d+\.)", source["text"]):
            if len(clause) <= 1000 and any(term in clause for term in terms) and re.search(r"없|못|금지|않|아니|다만|경우|목적|따라|따른|이상|미만|이내|한도|제외|본다", clause):
                focus.append(dict(source_id=source["id"],original_clause=clause))
    return focus[:16]


def qualified_paragraph_context(paragraph: Paragraph, citation: Citation, source: dict) -> None:
    """Restore the enclosing paragraph for an explicitly qualified article ref.

    This validates a paragraph number against its real circled marker, rather
    than treating an article/paragraph number as a regulatory amount.
    """
    text = source["text"]
    if text.count(citation.quote) != 1:
        return
    owning_article = hr_evidence.article_key(hr_evidence.section_heading(source.get("section", "")))
    for ref in re.finditer(r"(제\s*\d+\s*조(?:\s*의\s*\d+)?)\s*제\s*(\d+)\s*항", paragraph.text):
        if hr_evidence.article_key(ref[1]) != owning_article:
            continue
        number = int(ref[2])
        if not 1 <= number <= 20:
            continue
        marker = chr(0x2460+number-1)
        if text.count(marker) != 1:
            continue
        start = text.index(marker)
        following = re.search(r"[①-⑳]", text[start+1:])
        end = start+1+following.start() if following else len(text)
        position = text.index(citation.quote)
        if start <= position and position+len(citation.quote) <= end:
            if end-start > 4000:
                raise AnswerUnavailable("필수 인용 범위가 너무 길어 질문을 나누어야 해요.")
            citation.quote = text[start:end]


def check_general_leave_branch(draft: Draft, sources: list[dict], question: str) -> None:
    """Check a measured omission of the general rule beside a shorter exception.

    Durations come from the selected original source, never case IDs or gold.
    This is a narrow completeness guard, not general semantic verification.
    """
    subjects=set(re.findall(r"[가-힣]+휴직",question))
    if not subjects or not re.search(r"교육|일반|장기|각각|경우와",question):
        return
    for source in sources:
        rule=re.search(r"휴직[^\n]*?기간이\s*(\d+)\s*(개월|일|년)\s*이상인\s*경우와\s*(.+?)\s*(\d+)\s*(개월|일|년)\s*이상",source['text'])
        if not rule:
            continue
        for subject in subjects:
            if subject not in rule[3]:
                continue
            duration=re.escape(rule[1])+r"\s*"+re.escape(rule[2])+r"\s*이상"
            covered=any(re.search(re.escape(subject)+r"[^.\n]{0,70}"+duration,p.text) for p in draft.paragraphs)
            if not covered:
                error=AnswerUnavailable("질문의 휴직에 일반 기간 요건과 별도 예외를 함께 설명해야 해요.","CRITICAL_CONDITION_OMISSION")
                error.repair_details=dict(subject=subject,general_minimum=rule[1]+rule[2],source_id=source['id'],
                    instruction="질문의 휴직에 일반 기간 요건도 적용된다는 점과 별도 선행 조건이 붙은 예외를 본문에서 나누어 설명할 것")
                raise error


def check_absence_approval_branch(draft,sources,question):
    if not ('결근' in question and re.search(r'사전|승인',question)):return
    for source in sources:
        rule=re.search(r'사전에\s*소속장의\s*승인을\s*받아야\s*한다',source['text'])
        if not rule:continue
        prose=' '.join(p.text for p in draft.paragraphs)
        if '소속장' not in prose:
            error=AnswerUnavailable('결근의 승인 주체와 사전 승인 원칙을 함께 설명해야 해요.','CRITICAL_CONDITION_OMISSION')
            error.repair_details=dict(source_id=source['id'],original_clause=rule.group(),instruction='사전 소속장 승인 원칙과 불가피한 경우의 당일 사후 승인 절차를 구분해서 설명할 것')
            raise error


def check_measured_scope_omissions(draft,sources,question):
    prose=' '.join(p.text for p in draft.paragraphs)
    compact_prose=re.sub(r'\s','',prose)
    for source in sources:
        body=source['text'];compact_body=re.sub(r'\s','',body)
        cited_prose=' '.join(p.text for p in draft.paragraphs if any(c.source_id==source['id'] for c in p.citations))
        compact_cited=re.sub(r'\s','',cited_prose)
        issue=None
        # A directly requested transition rule must survive paragraph salvage.
        # Its rank ranges come from the current retrieved clause, not constants
        # or an assumed organizational rank hierarchy.
        transition=re.search(r'[^\n]*전환할\s*수\s*없다[^\n]*다만[^\n]*',body)
        if (transition and re.search(r'직장|직군',question) and '전환' in question
            and '전환' in hr_evidence.section_heading(source.get('section',''))):
            rule=transition.group()
            ranges=re.findall(r'\d+\s*직급\s*(?:이상|이하)',rule)
            has_principle=bool(re.search(r'전환[^.\n]*(?:없|금지|불가|못)|(?:원칙|원칙적)[^.\n]*(?:금지|불가)',cited_prose))
            has_exception=bool(re.search(r'다만|예외|불가피',cited_prose))
            if (not has_principle or not has_exception or
                any(re.sub(r'\s','',value) not in compact_cited for value in ranges)):
                error=AnswerUnavailable('직장·직군 전환의 금지 원칙과 예외 범위를 함께 설명해야 해요.','CRITICAL_CONDITION_OMISSION')
                error.repair_details=dict(source_id=source['id'],original_clause=rule,
                    instruction='이 원문 구간을 선택하여 금지 원칙과 예외의 직급 범위 문언, 전환 절차 및 결정 주체를 답변 본문에 모두 보존할 것. 직급 상하관계는 추론하지 말 것')
                raise error
        if ('가족' in question and '채용' in question and re.search(r'범위|구분',question)
            and '가족또는사적관계에의한지인' in compact_body and '지인' not in prose):
            issue='채용 금지 범위를 설명할 때 해당 원문에 함께 열거된 사적 관계의 지인도 설명할 것'
        if ('외부위원' in compact_cited and '외부관련전문가' in compact_body and '전문가' not in cited_prose):
            issue='단순 외부위원 수뿐 아니라 원문이 요구하는 외부 관련 전문가라는 자격도 설명할 것'
        if ('단시간' in question and '비정규직' in question and re.search(r'임금|급여',question) and re.search(r'산정|계산',question)
            and source.get('source_role')=='contract_template' and cited_prose):
            line=next((s['text'] for s in source_spans(source) if '가산임금율' in s['text']),None)
            if line:
                rates=re.findall(r'\d+(?:\.\d+)?\s*%',line)
                if any(re.sub(r'\s','',rate) not in compact_prose for rate in rates):
                    issue='두 자료의 임금 산정 원칙 비교에는 첨부 계약서 견본의 가산임금율과 적용되는 근로 범위도 함께 설명할 것'
        if issue:
            error=AnswerUnavailable('답변에서 질문에 필요한 적용 범위나 조건이 빠졌어요.','CRITICAL_CONDITION_OMISSION')
            error.repair_details=dict(source_id=source['id'],instruction=issue)
            raise error


def validate(draft: Draft, sources: list[dict], question: str = "", *, check_completeness=True) -> Draft:
    if any(source.get('review_only') is True or source.get('answer_eligible') is False for source in sources):
        raise AnswerUnavailable('추가 검토 원문은 답변 근거로 사용할 수 없어요.')
    allowed = {s["id"]: s for s in sources}
    if not 1 <= len(draft.paragraphs) <= 6 or len(draft.missing_information) > 8:
        raise AnswerUnavailable("답변 형식을 확인하지 못했어요.")
    if draft.status == "needs_review" and not draft.missing_information:
        raise AnswerUnavailable("추가 확인할 항목이 누락됐어요.")
    if any(not 1 <= len(value) <= 1500 or hr_evidence.PRIVATE.search(value) for value in draft.missing_information):
        raise AnswerUnavailable("추가 확인 항목에 표시할 수 없는 정보가 있어요.")
    for p in draft.paragraphs:
        restore_article_citations(p, allowed)
        consolidate_citations(p, allowed)
        if not 1 <= len(p.text) <= 1500 or not p.citations or len(p.citations) > 5:
            raise AnswerUnavailable("문장별 근거가 부족해요.")
        for c in p.citations:
            if c.source_id not in allowed or not 8 <= len(c.quote) <= 4000:
                raise AnswerUnavailable("허용된 원문과 인용이 일치하지 않아요.")
            c.quote = original_quote(c.quote, allowed[c.source_id]["text"])
            qualified_paragraph_context(p, c, allowed[c.source_id])
            # Scope terms may occur only in the article heading. Include that
            # actual heading in the quote rather than whitelisting its digits.
            text=allowed[c.source_id]["text"]
            if text.count(c.quote)==1:
                start=text.index(c.quote)
                end=start+len(c.quote)
                for ref in re.finditer(r"제\s*(\d+)\s*항",c.quote):
                    if re.search(r"제\s*\d+\s*조(?:의\s*\d+)?\s*$",c.quote[:ref.start()]):continue
                    number=int(ref.group(1))
                    if not 1<=number<=20:continue
                    marker=chr(0x2460+number-1)
                    if marker in c.quote or text.count(marker)!=1:continue
                    target=text.index(marker)
                    following=re.search(r"[①-⑳]",text[target+1:])
                    target_end=target+1+following.start() if following else len(text)
                    start,end=min(start,target),max(end,target_end)
                c.quote=text[start:end]
                prefix=text[:start]
                scope_words=re.findall(r"\d+\s*(?:직급|차사업소)",p.text)
                if start<=500 and any(word not in c.quote and word in prefix for word in scope_words):
                    c.quote=text[:start+len(c.quote)]
            if len(c.quote) > 4000:
                raise AnswerUnavailable("인용 범위가 너무 길어 표시하지 않았어요.")
        evidence = " ".join(c.quote for c in p.citations)
        if (re.search(r'별도(?:의)?\s*(?:규정|기준|지침|절차)에\s*따라',p.text)
            and not re.search(r'별도|따로|정하는|지침|시행세칙|준용|따른다|법령|정관',evidence)):
            error=AnswerUnavailable('원문에 없는 별도 규정이나 기준을 추가할 수 없어요.','UNSUPPORTED_EXTERNAL_AUTHORITY')
            error.repair_details=dict(instruction='이 출처에는 별도 기준에 따른다는 위임이 없으므로 그런 표현을 빼고 해당 조항 자체의 조건만 설명할 것')
            raise error
        # A choice of schedule/method must not turn the underlying mandatory
        # provision into an optional grant. Guard the observed narrow failure.
        if (re.search(r'휴게[^\n]*부여한다',evidence) and re.search(r'부여할\s*수\s*있',p.text)
            and not re.search(r'부여(?:해야|하여야|합니다|한다|하도록\s*(?:정|규정))',p.text)):
            error=AnswerUnavailable('휴게 부여 의무와 일괄·분할 방식의 선택을 구분해야 해요.','SOURCE_MODALITY_CHANGED')
            error.repair_details=dict(instruction='휴게는 부여한다는 의무를 유지하고 선택 가능한 것은 일괄 또는 분할 방식임을 구분할 것')
            raise error
        if (re.search(r'정부의\s*지시가\s*있을\s*때에는\s*이에\s*따르',evidence)
            and re.search(r'정부[^.\n]*(?:있거나|또는)[^.\n]*정할\s*수',p.text)):
            error=AnswerUnavailable('정부 지시의 준수와 상호 필요에 따른 변경 가능성을 구분해야 해요.','SOURCE_MODALITY_CHANGED')
            error.repair_details=dict(instruction='정부 지시가 있으면 그 지시에 따르는 의무와 상호 필요에 따라 달리 정할 수 있는 경우를 각각 설명할 것')
            raise error
        # Job grades are organizational ranks, not ordinary numeric inequality.
        # Until an authorized hierarchy is provided, do not infer that a different
        # grade is included/excluded from an exception's '이상/이하' wording.
        rank_limits={int(n) for n in re.findall(r"다만[^.\n]*?(\d+)\s*직급\s*(?:이하|이상)",evidence)}
        if rank_limits:
            for sentence in re.split(r"(?<=[.!?])\s+",p.text):
                claim=re.search(r"(?:이\s*예외|예외\s*범위)[^.]*?(\d+)\s*직급[^.]*?(?:포함|적용|해당)",sentence)
                if not claim:claim=re.search(r'(\d+)\s*직급[^.]*예외[^.]*(?:포함|적용|해당|전환[^.]*가능)',sentence)
                uncertainty=re.search(r"(?:확인|단정).{0,15}(?:필요|없|못|어렵|않)|확인(?:해야|하여야)|추가\s*확인|불명|미확인",sentence)
                if claim and int(claim[1]) not in rank_limits and not uncertainty:
                    error=AnswerUnavailable("직급의 상하관계 근거 없이 예외의 포함·제외를 확정할 수 없어요.","UNVERIFIED_RANK_SCOPE")
                    error.repair_details=dict(source_boundary_grades=sorted(rank_limits),
                        instruction="원문의 직급 범위 문언은 설명하되, 다른 직급의 포함 또는 제외는 직급 체계 근거 확인 필요로 남길 것")
                    raise error
        # Measured false permission: a free-use principle was expanded to a
        # personal outing even though another retrieved clause lists permitted
        # purposes. Keep that interpretation for review instead of granting it.
        if re.search(r"개인\s*용무|사적.*외출", question) and re.search(r"외출|근무장소.*밖|밖으로.*나가", question):
            purpose_rule = any(re.search(r"외출은\s+[^\n]+목적으로\s*사용할\s*수\s*있다", s["text"]) for s in sources)
            if purpose_rule:
                for sentence in re.split(r"(?<=[.!?])\s+", p.text):
                    if (re.search(r"근무장소\s*밖|근무\s*장소\s*밖|개인\s*용무",sentence)
                        and re.search(r"가능하|허용되|볼\s*수\s*있",sentence)
                        and not re.search(r"없|못|어렵|불가|아니|않",sentence)):
                        raise AnswerUnavailable("원문에 열거되지 않은 목적의 외출 허용은 확인이 필요해요.")
        # This catches a measured logical weakening, not full semantic truth.
        # Ambiguous connective interpretation must be reviewed, not guessed.
        for connective in re.finditer(r"([가-힣]{2,})\s+및\s+([가-힣]{2,})",evidence):
            if not re.match(r"\s*(?:모두\s*)?(?:미달|충족|일치|완료)",evidence[connective.end():]):continue
            left,right=connective.groups()
            if len(right)>2 and right[-1] in "이가을를은는":right=right[:-1]
            if re.search(re.escape(left)+r"\s*또는\s*"+re.escape(right),p.text):
                error=AnswerUnavailable("원문의 조건 연결 표현이 달라 추가 확인이 필요해요.",'SOURCE_CONNECTIVE_CHANGED')
                error.repair_details=dict(left=left,right=right,original_connective='및',
                    instruction='이 조건의 원문 연결 표현을 그대로 유지하고 및을 또는이나 둘 중 하나로 풀어 쓰지 말 것')
                raise error
        context = " ".join(allowed[c.source_id].get("section", "") + " " + allowed[c.source_id]["text"] for c in p.citations)
        article = r"제\s*\d+\s*조(?:의\s*\d+)?"
        normalize = lambda text: re.sub(r"\s+", "", text)
        known_articles = {normalize(ref) for ref in re.findall(article, context)}
        if any(normalize(ref) not in known_articles for ref in re.findall(article, p.text)):
            raise AnswerUnavailable("출처에 없는 조문 번호가 있어 표시하지 않았어요.")
        numbers = lambda text: {Decimal(value.replace(",", "")) for value in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", text)}
        factual_text = re.sub(article, "", p.text)
        for paragraph_ref in re.finditer(r"제\s*(\d+)\s*항",factual_text):
            number=int(paragraph_ref.group(1))
            if 1<=number<=20 and chr(0x2460+number-1) in evidence:
                factual_text=factual_text.replace(paragraph_ref.group(0),"해당 항")
        # Exact source titles/version labels identify the source; they are not
        # benefit amounts or limits. Every other factual number still needs a quote.
        for c in p.citations:
            title = allowed[c.source_id].get("title", "")
            if title:
                factual_text = factual_text.replace(title, "")
            from . import hr_template_context
            factual_text = hr_template_context.without_form_identifier(factual_text, allowed[c.source_id])
        # A user's scenario is not a regulatory amount. Only an explicitly
        # labelled, verbatim question quote can be excluded from this check.
        for match in re.finditer(r'질문의\s*“([^”]+)”', factual_text):
            if question and match.group(1) in question:
                factual_text = factual_text.replace(match.group(0), "질문의 해당 조건")
        # A verbatim scenario value explicitly labelled as coming from the
        # question is not a policy amount. Keep every unlabelled amount checked.
        scenario_spans=[]
        for match in re.finditer(r'\d+\s*(?:시간|개월|직급|일|년|주|세)(?:\s*(?:이상|미만|이하|초과))?',factual_text):
            prefix=factual_text[max(0,match.start()-55):match.start()]
            suffix=factual_text[match.end():match.end()+25]
            if (question and match.group() in question and re.search(r'질문(?:처럼|에서\s*(?:제시|가정)한)[^.。\n]*$',prefix)
                and re.search(r'으로|인\s*경우|일\s*때|이어도|정한',suffix)):
                scenario_spans.append(match.span())
        for a,b in reversed(scenario_spans):factual_text=factual_text[:a]+'질문에서 제시한 조건값'+factual_text[b:]
        # Exact unit equivalence, not a guessed benefit or an arithmetic result.
        for numeric, original in ((r"(?<!\d)1\s*년\s*미만", r"연\s*미만"), (r"(?<!\d)1\s*개월\s*미만", r"월\s*미만")):
            if re.search(original, evidence):
                factual_text = re.sub(numeric, "해당 단위 미만", factual_text)
        unsupported = numbers(factual_text) - numbers(evidence)
        if unsupported:
            error = AnswerUnavailable("인용에 없는 수치가 있어 표시하지 않았어요.")
            error.repair_details = dict(unsupported_numbers=sorted(str(n) for n in unsupported),
                instruction="규정 수치라면 그 실제 원문 구간을 추가 선택하고, 질문에만 나온 수치라면 반복하지 말 것")
            raise error
        if hr_evidence.PRIVATE.search(p.text):
            raise AnswerUnavailable("답변에 표시할 수 없는 정보가 있어요.")
    if check_completeness:
        check_general_leave_branch(draft,sources,question)
        check_absence_approval_branch(draft,sources,question)
        check_measured_scope_omissions(draft,sources,question)
    return draft


def finalize(draft: Draft,sources: list[dict],question: str=""):
    """Validate visible text, withhold unverifiable paragraphs, expose source conditions.

    Partial output always requires review. Never turn a discarded claim into a
    validated statement or claim the remaining text is semantically complete.
    """
    if hr_evidence.PRIVATE.search(draft.model_dump_json()):
        raise AnswerUnavailable("답변에 표시할 수 없는 정보가 있어요.")
    partial=False
    try:
        draft=validate(draft,sources,question)
    except AnswerUnavailable as original_error:
        if original_error.code in {"CRITICAL_CONDITION_OMISSION","UNVERIFIED_RANK_SCOPE","SOURCE_MODALITY_CHANGED","SOURCE_CONNECTIVE_CHANGED","UNSUPPORTED_EXTERNAL_AUTHORITY"}:
            raise
        valid=[]
        for paragraph in draft.paragraphs:
            try:
                checked=validate(Draft(status="answered",paragraphs=[paragraph],missing_information=[]),sources,question,check_completeness=False)
                valid.extend(checked.paragraphs)
            except AnswerUnavailable:pass
        if not valid:raise original_error
        partial=True
        missing=[s for s in draft.missing_information if 0<len(s)<=1500]
        if len(missing)!=len(draft.missing_information) or len(missing)>7:raise original_error
        draft=Draft(status="needs_review",paragraphs=valid,missing_information=["일부 추가 설명은 원문 근거를 확인하지 못해 표시하지 않았어요."]+missing)
        draft=validate(draft,sources,question)
    conditions=hr_conditions.build([p.model_dump() for p in draft.paragraphs],sources)
    cited_ids={c.source_id for p in draft.paragraphs for c in p.citations}
    # The measured compound obligation has an unresolved exception antecedent.
    # Do not turn a model's preferred reading into a confirmed scope decision.
    ambiguous_exception=any(s['id'] in cited_ids and re.search(
        r'귀임[^\n]*경비[^\n]*회수[^\n]*다만[^\n]*그러하지\s*아니한다',s['text']) for s in sources)
    if ambiguous_exception:
        draft.status='needs_review'
        draft.missing_information=list(dict.fromkeys(draft.missing_information+[
            "원문에 함께 쓰인 귀임·경비 회수 의무 중 단서의 ‘그러하지 아니한다’가 어디까지 적용되는지는 추가 확인이 필요해요."]))
    if conditions["condition_review_required"]:
        draft.status="needs_review"
        draft.missing_information=list(dict.fromkeys(draft.missing_information+["조건 원문의 전체 범위를 추가로 확인해야 해요."]))
    if len(draft.missing_information)>8:raise AnswerUnavailable("미확인 조건이 많아 질문 범위를 좁혀 원문을 확인해야 해요.")
    return draft,dict(**conditions,partial_verified_text=partial)


def finalize_grounded_summary(draft: Draft, sources: list[dict], question: str) -> tuple[Draft, dict]:
    if draft.status != "answered" or draft.missing_information:
        raise AnswerUnavailable(NO_APPROVED_EVIDENCE, "INSUFFICIENT_APPROVED_EVIDENCE_WITHHELD")
    draft, conditions = finalize(draft, sources, question)
    if draft.status != "answered" or draft.missing_information or not conditions["source_conditions"]:
        raise AnswerUnavailable(NO_APPROVED_EVIDENCE, "UNVERIFIED_SUMMARY_WITHHELD")
    for paragraph in draft.paragraphs:
        # A display heading must not disguise verbatim text as a summary.
        body = re.sub(r"^\s*\*\*[^*\r\n]{1,32}\*\*\r?\n", "", paragraph.text, count=1)
        compact = re.sub(r"\s+", "", body)
        if (re.search(r"(?m)^\s*[①-⑳]", body)
            or (len(compact) >= 35 and any(compact in re.sub(r"\s+", "", c.quote) for c in paragraph.citations))):
            raise AnswerUnavailable(NO_APPROVED_EVIDENCE, "ORIGINAL_TEXT_IN_SUMMARY_WITHHELD")
        evidence = " ".join(c.quote for c in paragraph.citations)
        if (re.search(r"(?:경우|때)(?:에)?만\s*(?:가능|허용)", paragraph.text)
            and re.search(r"(?:경우|때)(?:에)?는[^.]{0,180}(?:보고|제출|신고|통보)(?:를|을)?\s*(?:해야|하여야)", evidence)
            and not re.search(r"경우에만|때에만|한하여|한해서|한정|허용|가능|할\s*수\s*(?:있|없)", evidence)):
            raise AnswerUnavailable(NO_APPROVED_EVIDENCE, "CONDITIONAL_DUTY_IS_NOT_PERMISSION")
        month = r"(?:해당\s*(?:달|월)|퇴직(?:\s*(?:한|하는))?\s*(?:달|월)|당월|그\s*달)"
        workdays = r"\d+\s*일\s*이상\s*근무"
        if (re.search(workdays + r"\s*후\s*퇴직", evidence)
            and re.search(month + r"[^.\n]{0,12}(?:" + workdays + r"|근무\s*일수)", paragraph.text)
            and not re.search(month + r"[^.\n]{0,12}" + workdays + r"\s*후\s*퇴직", evidence)):
            raise AnswerUnavailable(NO_APPROVED_EVIDENCE, "UNSUPPORTED_WORKDAY_PERIOD")
    return draft, conditions


def source_transition_excerpt(question,sources):
    """Keep a directly requested rule visible if the generated summary omits it.

    Verbatim source text only, still needs_review. No inferred rank ordering,
    qualification decision, fixed source ID, or generated regulatory facts.
    """
    if not (re.search(r'직장|직군',question) and '전환' in question):return None
    facts=[]
    for source in sources:
        if '전환' not in hr_evidence.section_heading(source.get('section','')):continue
        rule=re.search(r'[^\n]*전환할\s*수\s*없다[^\n]*다만[^\n]*',source['text'])
        if rule and len(rule.group())<=1300:facts.append((source,rule.group()))
    if not facts or len({text for _,text in facts})!=1:return None
    source,text=facts[0]
    return Draft(status='needs_review',paragraphs=[Paragraph(
        text='직장·직군 전환에 관한 원문입니다.\n'+text,
        citations=[Citation(source_id=source['id'],quote=text)])],missing_information=[
        '핵심 조건의 요약을 확정하지 못해 해당 조항 원문을 그대로 표시했어요. 세부 적용 여부와 별도 운영 기준은 추가 확인이 필요해요.'])


def source_payday(question,plan,sources):
    """Read an unambiguous employee payday from an actual retrieved rule.

    This narrow fact needs no generated policy wording. Other employment
    scopes, clock times, actual transfers and conflicting dates use the full
    source-comparison path. No day or exception is stored in the code.
    """
    if (plan is None or plan.proposal.intents!=['regular_payday'] or
        plan.proposal.employment not in {'unspecified','regular'}):return None
    if re.search(r'몇\s*시|시각|은행|계좌.*반영|입금.*완료|실제|누락|미지급|지연|늦|왜|오늘|내일|이번|다음\s*달|[12]\d{3}\s*년',question):return None
    from .query_strategy import extract_regular_payday
    facts=[]
    for source in sources:
        if (hr_evidence.title_key(source['title'])!='연봉및복리후생관리규정' or
            '제3장 직원연봉' not in source['section'] or
            re.search(r'계약서|서식|별지|성과연봉|퇴직|임원',source['section'])):continue
        fact=extract_regular_payday(source['section'],source['text'])
        if fact and len(source['text'])<=4000:facts.append((source,fact))
    if not facts or len({fact[0] for _,fact in facts})!=1:return None
    source,(day,preceding)=facts[0]
    text=f'제공된 한국전력 직원 보수 규정의 정기 지급일은 매월 {day}일입니다.'
    if preceding:
        days=[word for word in ['휴일','토요일'] if word in source['text']]
        if days:text+=' 지급일이 '+' 또는 '.join(days)+'이면 그 전일에 지급합니다.'
    return Draft(status='answered',paragraphs=[Paragraph(text=text,citations=[Citation(source_id=source['id'],quote=source['text'])])],missing_information=[])


def source_retirement_date_comparison(sources: list[dict]) -> Draft | None:
    """Read both provisions of the retirement date rule in the same version."""
    timing = [
        source for source in sources if hr_evidence.title_key(source["title"]) == "취업규칙"
        and re.fullmatch(r"제\s*\d+\s*조\s+시기", hr_evidence.section_heading(source["section"]))
        and re.search(r"명예\s*퇴직\s*시기", source["text"])
    ]
    if len(timing) != 1:
        return None
    rule = timing[0]
    regular = re.search(
        r"①\s*(제\s*\d+\s*조)의\s*규정에\s*따른\s*퇴직\s*시기는\s*"
        r"(\d{1,2}\s*월\s*\d{1,2}\s*일\s*(?:및|또는)\s*\d{1,2}\s*월\s*\d{1,2}\s*일)자로\s*한다\.",
        rule["text"])
    honorary = re.search(
        r"③\s*제\s*\d+\s*조\s*의\s*\d+의\s*규정에\s*의한\s*명예\s*퇴직\s*시기는\s*"
        r"([가-힣]{2,20}(?:이|가))\s*따로\s*정한다\.", rule["text"])
    if not regular or not honorary:
        return None
    referenced = [source for source in sources if source["title"] == rule["title"]
        and source["version"] == rule["version"]
        and hr_evidence.article_key(hr_evidence.section_heading(source["section"])) == hr_evidence.article_key(regular[1])
        and re.fullmatch(r"제\s*\d+\s*조\s+정년\s*퇴직", hr_evidence.section_heading(source["section"]))]
    if len(referenced) != 1:
        return None
    regular_source = referenced[0]
    return Draft(status="answered", paragraphs=[
        Paragraph(text=f"명예퇴직 시기는 {honorary[1]} 따로 정합니다.",
                  citations=[Citation(source_id=rule["id"], quote=honorary[0])]),
        Paragraph(text=f"정년퇴직 시기는 {regular[2]}입니다.",
                  citations=[Citation(source_id=rule["id"], quote=regular[0]),
                             Citation(source_id=regular_source["id"], quote=regular_source["text"])]),
    ], missing_information=[])


def prompt_metadata() -> dict:
    return hr_prompts.metadata()


def direct_rule_answers_enabled() -> bool:
    return os.getenv("KLINK_HR_INTEGRATED") == "1" and os.getenv("KLINK_HR_DIRECT_RULE_ANSWERS", "1") == "1"


def generate(question: str, conversation_context: dict | None = None, *, evidence_provider=None, prompt_variant=None) -> dict:
    if not 2 <= len(question.strip()) <= 500:
        raise AnswerUnavailable("개인정보나 키를 제외한 일반 인사 업무 질문을 입력해 주세요.")
    from . import hr_preflight
    local = hr_preflight.decide(question)
    if local:
        return local.response()
    question = hr_preflight.hr_scope.employee_question(question)
    uploaded = evidence_provider is not None
    integrated = uploaded or os.getenv("KLINK_HR_INTEGRATED") == "1"
    direct_rules = not uploaded and direct_rule_answers_enabled()
    base = dict(company=evidence_provider.company if uploaded else "KEPCO", ktcs_applicable=False,
        employee_data_sent=False, human_approved=False,
        notice=("로그인한 본인이 업로드한 PDF의 설명용 자료입니다. 조직의 사규 적용·현행성·승인은 별도 확인 대상입니다."
                if uploaded else "한국전력 공개 대체자료의 자동 검토 범위입니다. KTcs 현행 규정·실직원 자격·조직의 최종 승인이 아닙니다."),
        retrieval=evidence_provider.summary() if uploaded else hr_evidence.summary(),prompt_metadata=prompt_metadata())
    calls=[]
    semantic_plan=None
    guard_question=question
    def check_evidence(rows, during_generation=False):
        if not uploaded and not integrated and os.getenv('KLINK_HR_LIVE_561') != '1':
            return rows, None
        from . import hr_source_verification
        try:
            return (evidence_provider.verify(guard_question, rows) if uploaded else
                    hr_source_verification.verify(guard_question, rows)), None
        except (hr_source_verification.SourceUnavailable, ValueError):
            return [], dict(**base, status='needs_review', paragraphs=[], sources=[], provider_calls=calls,
                source_conditions=[], condition_review_required=[],
                missing_information=['답변 근거의 원문·버전·허용 범위를 확인하지 못해 답변을 보류했어요.'],
                validation=('SOURCE_CHANGED_DURING_GENERATION_WITHHELD' if during_generation else
                    'SOURCE_PROVENANCE_CHECK_FAILED_NO_GENERATION'),
                generated_text_withheld=during_generation)
    from . import hr_intent
    try:
        context=hr_intent.prepare_context(question,conversation_context)
    except hr_intent.IntentUnavailable as error:
        return dict(**base,status='needs_review',paragraphs=[],sources=[],provider_calls=[],
            missing_information=[str(error)],validation=error.code,
            conversation_context=dict(status='reset_required',history_turns=0,used_turns=[],
                assistant_answers_used=False,history_as_evidence=False,current_question_preserved=True))
    base['conversation_context']=context.metadata()
    from . import hr_source_scope
    held=[] if uploaded else hr_source_scope.held_named_documents(question,hr_evidence.local_evidence.corpus_path())
    for turn in ([] if uploaded else context.history):
        held.extend(hr_source_scope.held_named_documents(turn['question'],hr_evidence.local_evidence.corpus_path()))
    held=list(dict.fromkeys(held))
    if held:
        return dict(**base,status='needs_review',paragraphs=[],sources=[],provider_calls=[],
            missing_information=['요청한 '+ ' · '.join(held)+' 원문은 보유하고 있지만, 표 구조·조문 경계 또는 적용 범위의 추가 검토가 필요해 답변 생성을 보류했어요. 추가 검토 원문 검색에서 확인할 수 있어요.'],
            validation='NAMED_SOURCE_HELD_NO_SUBSTITUTE_OR_GENERATION',review_search_available=True,held_documents=held)
    if integrated and not uploaded:
        from . import hr_payroll
        night_reference = hr_payroll.night_allowance_reference(hr_preflight.normalize(question))
        if night_reference is not None:
            return dict(**base, **night_reference)
        if not context.history:
            from . import hr_policy_detail
            detail = hr_policy_detail.requested(question)
            if detail:
                eligible = (row for row in hr_evidence.corpus()[0]
                            if hr_evidence.query_source_allowed(question, row))
                if not hr_policy_detail.has_relevant_text(detail, eligible):
                    return dict(**base,status='needs_review',paragraphs=[],sources=[],provider_calls=calls,
                        missing_information=[f'{detail[1]}에 관한 기준은 연결된 원문에서 확인하지 못했어요.'],
                        validation='NO_APPROVED_SOURCE_NO_GENERATION')

    def extracted_reply(answer, sources):
        draft, conditions = finalize_grounded_summary(answer, sources, guard_question)
        cited = {c.source_id for p in draft.paragraphs for c in p.citations}
        return dict(**base, **draft.model_dump(), **conditions,
            sources=[{k:v for k,v in s.items() if k!='score'} for s in sources if s['id'] in cited],
            provider_calls=calls, answer_method="SOURCE_EXTRACTED_FACTS",
            quote_method="APPLICATION_RECONSTRUCTED_ORIGINAL_SPANS_NO_GENERATED_QUOTES",
            validation="FINAL_DETERMINISTIC_REVALIDATION_NOT_NEW_GENERATION")

    from . import hr_rule_facts
    def answer_rules(rules):
        if not rules:
            return None
        verified, source_failure = check_evidence([source for _, source in rules])
        if source_failure is not None:
            return source_failure
        paragraphs = []
        for (rule, _), source in zip(rules, verified, strict=True):
            facts = rule.render(source["text"])
            if not facts:
                return None
            paragraphs.extend(Paragraph(text=text, citations=[Citation(source_id=source["id"], quote=quote)
                                   for quote in quotes]) for text, quotes in facts)
        try:
            return extracted_reply(Draft(status="answered", paragraphs=paragraphs, missing_information=[]), verified)
        except AnswerUnavailable:
            return None

    def answer_rule(rule):
        if rule is None:
            return None
        try:
            source = hr_rule_facts.select_source(guard_question, rule)
        except ValueError:
            source = None
        return answer_rules([(rule, source)]) if source is not None else None

    if direct_rules:
        try:
            overtime_rules = hr_rule_facts.overtime_references(question)
        except ValueError:
            overtime_rules = []
        overtime_answer = answer_rules(overtime_rules)
        if overtime_answer is not None:
            return overtime_answer
        previous = context.history[-1] if context.history else None
        rule = hr_rule_facts.match_return_followup(question, previous) if previous else hr_rule_facts.match(question)
        if rule and previous and len(question) + len(previous["question"]) < 500:
            guard_question = question + "\n" + previous["question"]
            base["conversation_context"] = context.metadata([previous["turn"]])
        elif previous:
            rule = None
        extracted = answer_rule(rule)
        if extracted is not None:
            return extracted
        guard_question = question
        base["conversation_context"] = context.metadata()
    from . import hr_retrieval_rules
    retirement_application = (integrated and not uploaded and not direct_rules and not context.history
                              and "retirement_application" in hr_retrieval_rules.retrieval_plan(question)["topics"])
    if direct_rules and not context.history and hr_retrieval_rules.compares_retirement_dates(question):
        try:
            timing_sources = hr_evidence.search(question, limit=5)
        except ValueError:
            timing_sources = []
        if timing_sources and not hr_evidence.ambiguous_versions(question, timing_sources):
            timing_sources, source_failure = check_evidence(timing_sources)
            if source_failure is not None:
                return source_failure
            timing_answer = source_retirement_date_comparison(timing_sources)
            if timing_answer:
                return extracted_reply(timing_answer, timing_sources)
    if os.getenv('KLINK_HR_INTENT_MODE')=='llm':
        from . import hr_intent
        try:
            semantic_plan=(hr_intent.understand(question) if conversation_context is None else
                hr_intent.understand(question,conversation_context=conversation_context))
            guard_question=semantic_plan.guarded_question(question)
        except hr_intent.IntentUnavailable as error:
            if error.call:calls.append(error.call)
            return dict(**base,status='needs_review',paragraphs=[],sources=[],missing_information=[str(error)],
                validation=error.code,provider_calls=calls)
        if semantic_plan.call:
            calls.append(semantic_plan.call)
        if (integrated and not context.history and semantic_plan.call
                and semantic_plan.proposal.status == "needs_clarification"
                and (uploaded or retirement_application or hr_evidence.has_explicit_policy_subject(question))):
            # A named rule or a direct, indexed article subject is enough to
            # search. The answer still requires checked evidence and scope.
            semantic_plan = semantic_plan.use_original_topic()
        base['understanding']=semantic_plan.metadata()
        base['conversation_context']=semantic_plan.context_metadata or context.metadata()
        if semantic_plan.proposal.status=='out_of_scope' and not integrated:
            from . import hr_general
            if not hr_general.requires_hr_sources(question):
                try:
                    general=hr_general.generate(question)
                except hr_general.GeneralUnavailable as error:
                    raise AnswerUnavailable(str(error),'GENERAL_RESPONSE_UNAVAILABLE') from None
                # General knowledge is not company-policy evidence. Keep source
                # metadata separate from the verified regulation answer path.
                general_base={k:v for k,v in base.items() if k not in {'retrieval','understanding','notice'}}
                general_calls=calls+general.pop('provider_calls')
                return dict(**general_base,**general,provider_calls=general_calls)
        if semantic_plan.proposal.status!='ready':
            if semantic_plan.proposal.status=='needs_clarification':
                message=('확인하려는 인사 업무와 적용 조건을 조금 더 구체적으로 적어 주세요.'
                    if integrated else semantic_plan.proposal.clarifying_question)
                if integrated:
                    base['understanding']['clarification']=message
                validation='QUESTION_CLARIFICATION_REQUIRED'
            else:
                message=NO_APPROVED_EVIDENCE if integrated else '인사 규정·휴가·급여 등 업무 범위의 질문을 입력해 주세요.'
                validation='NO_APPROVED_SOURCE_NO_GENERATION' if integrated else 'OUTSIDE_HR_SCOPE'
            return dict(**base,status='needs_review',paragraphs=[],sources=[],missing_information=[message],
                validation=validation,provider_calls=calls)
    elif context.history:
        return dict(**base,status='needs_review',paragraphs=[],sources=[],provider_calls=[],
            missing_information=['대화 맥락의 의미 분석 연결을 확인해야 해요. 현재 질문에 업무와 조건을 함께 적어 주세요.'],
            validation='CONTEXT_UNDERSTANDING_REQUIRED')
    if integrated and not uploaded:
        if retirement_application:
            rule = hr_rule_facts.match(question)
            if rule and rule.render is hr_rule_facts.honorary_retirement_application:
                extracted = answer_rule(rule)
                if extracted is not None:
                    return extracted
        from . import hr_leave_compensation
        reference = hr_leave_compensation.explain(question, semantic_plan)
        if reference is not None:
            return dict(**base, **reference, provider_calls=calls, model=semantic_plan.model)
    try:
        with hr_trace.stage("retrieval"):
            sources = (evidence_provider.search(question,semantic_plan) if uploaded else
                hr_evidence.search(question, limit=5,semantic_plan=semantic_plan) if semantic_plan else hr_evidence.search(question,limit=5))
    except ValueError:
        return dict(**base,status="needs_review",paragraphs=[],sources=[],missing_information=["한전 전용 의미 검색의 준비 상태를 확인해야 해요. 확인 전 답변을 생성하지 않았어요."],
            validation="KEPCO_RETRIEVAL_UNAVAILABLE_NO_GENERATION",provider_calls=calls)
    if not sources:
        return dict(**base, status="needs_review", paragraphs=[], missing_information=[NO_APPROVED_EVIDENCE],
            sources=[],provider_calls=calls,validation="NO_APPROVED_SOURCE_NO_GENERATION")
    sources, source_failure = check_evidence(sources)
    if source_failure is not None:
        return source_failure
    if any(s.get('review_only') is True or s.get('answer_eligible') is False for s in sources):
        return dict(**base,status='needs_review',paragraphs=[],sources=[],provider_calls=calls,
            missing_information=['추가 검토 원문은 답변 근거로 사용할 수 없어요.'],validation='REVIEW_ONLY_SOURCE_NOT_FOR_GENERATION')
    ambiguous=set(hr_evidence.ambiguous_versions(question,sources))
    explicitly_requested=any(hr_evidence.title_key(s['title']) in hr_evidence.title_key(question) for s in sources if s['id'] in ambiguous)
    if sources[0]['id'] in ambiguous or explicitly_requested:
        return dict(**base,status='needs_review',paragraphs=[],sources=[{k:v for k,v in s.items() if k!='score'} for s in sources],provider_calls=calls,
            missing_information=['같은 규정의 여러 수집 버전이 있어 적용할 원문 버전을 먼저 확인해야 해요.'],validation='AMBIGUOUS_SOURCE_VERSION_NO_GENERATION')
    if ambiguous:
        sources=[s for s in sources if s['id'] not in ambiguous]
        base['retrieval']['unselected_version_candidates_excluded']=len(ambiguous)
    factual=None if uploaded else source_payday(question,semantic_plan,sources)
    if factual:
        draft,condition_data=finalize(factual,sources,guard_question)
        return dict(**base,**draft.model_dump(),**condition_data,
            sources=[{k:v for k,v in s.items() if k!='score'} for s in sources],model=semantic_plan.model,
            provider_calls=calls,answer_method='SOURCE_EXTRACTED_FACTS',
            quote_method='APPLICATION_RECONSTRUCTED_ORIGINAL_SPANS_NO_GENERATED_QUOTES',
            semantic_review=dict(method='source_fact_extraction_and_code_checks',independent=False,human_approved=False),
            validation='SOURCE_EXTRACTED_DAY_AND_EXCEPTION_NOT_HUMAN_APPROVAL')
    key, model = benefit_explanation.settings()
    if not key or not model:
        raise AnswerUnavailable("서버의 GPT 키와 지정 모델 설정이 필요해요.", "CONFIGURATION_REQUIRED")
    uses_memory = bool(semantic_plan and (semantic_plan.topic_quotes or semantic_plan.context_conditions))
    instructions = hr_prompts.read("grounded_answer" if integrated else "answer")
    if uses_memory or not integrated:
        instructions += "\n" + hr_prompts.read("memory")
    integrated_constraints = ""
    if integrated:
        integrated_constraints = "\n" + hr_prompts.read("grounded_condition")
        if uses_memory:
            integrated_constraints += "\n" + hr_prompts.read("grounded_followup")
        instructions += integrated_constraints
    if integrated and not uploaded:
        from operations import ai_prompts
        variant = prompt_variant if prompt_variant is not None else ai_prompts.active()
        presentation = ai_prompts.instructions(variant)
        if presentation:
            instructions += "\n[답변 표현]\n"+presentation
        base["operator_prompt_variant"] = variant["id"]
    if uploaded:
        from pathlib import Path
        scope_instructions=(Path(__file__).parent/'prompts/hr_uploaded_20261124_v1/scope.txt').read_text(encoding='utf-8')
        instructions += '\n'+scope_instructions
        integrated_constraints += '\n'+scope_instructions
        base['uploaded_prompt_sha256']=__import__('hashlib').sha256(scope_instructions.encode()).hexdigest()
    answer_input = dict(question=question,
            reference_scope=dict(company=evidence_provider.company if uploaded else 'KEPCO',task='EXPLAIN_PROVIDED_SOURCE_SNAPSHOT',
                currentness_verified=False,human_approved=False,
                common_reference_limitations_rendered_separately=True),
            sources=[{**{k: s.get(k) for k in ("id", "title", "section", "version", "company", "employee_scope", "effective_status", "review_status", "human_approved", "ktcs_applicable","source_role","source_context")},
            "source_spans":[dict(id=span["id"],text=span["text"]) for span in source_spans(s)]} for s in sources])
    if semantic_plan:
        answer_input['question_meaning']=dict(topics=[hr_intent.CATALOG[i][0] for i in semantic_plan.proposal.intents],
            employment=semantic_plan.proposal.employment,
            question_conditions=list(semantic_plan.conditions),
            answer_focus=[hr_intent.ANSWER_FOCUS[i] for i in semantic_plan.proposal.intents if i in hr_intent.ANSWER_FOCUS])
        if uses_memory:
            answer_input['conversation_context']=semantic_plan.answer_context()
    payload = dict(model=model, instructions=instructions,
        input=json.dumps(answer_input, ensure_ascii=False, separators=(",", ":")),
        text={"format": dict(type="json_schema", name="hr_source_span_answer", strict=True, schema=span_schema(sources))}, truncation="disabled")
    from openai import OpenAI, RateLimitError, APITimeoutError, AuthenticationError
    verified_sources=[{k: v for k, v in s.items() if k != "score"} for s in sources]
    def withheld(reason, validation, **details):
        _, source_failure = check_evidence(sources, during_generation=True)
        if source_failure is not None:
            return source_failure
        return dict(**base,status="needs_review",paragraphs=[],missing_information=[reason],sources=[] if integrated else verified_sources,
            model=model,validation=validation,generated_text_withheld=True,provider_calls=calls,**details)
    def create_answer(client, request, tokens, phase, output_limit):
        with hr_trace.stage(phase):
            response = client.responses.create(**request, store=False, max_output_tokens=output_limit)
        calls.append(dict(phase=phase, token_count=tokens, usage=response.usage.model_dump() if response.usage else None,
                          response_id=getattr(response,'id',None), provider_model=getattr(response,'model',model),
                          provider_status=response.status))
        return response

    try:
        with OpenAI(api_key=key, timeout=75, max_retries=0) as client:
            count = client.responses.input_tokens.count(**payload).input_tokens
            if not 0 < count <= 8192:
                return dict(**base, status="needs_review", paragraphs=[], sources=[], token_count=count,
                    missing_information=["필수 원문을 보존한 근거 묶음이 요청 한도를 넘어 질문 범위를 좁혀야 해요."])
            response = create_answer(client, payload, count, "draft", 6000)
            _, source_failure = check_evidence(sources, during_generation=True)
            if source_failure is not None:
                return source_failure
            if response.status != "completed":
                return withheld("답변이 한도 안에서 완성되지 않아 검증된 원문을 먼저 확인해 주세요.","INCOMPLETE_DRAFT_WITHHELD",token_count=count)
            try:
                candidate_refs=SpanDraft.model_validate_json(response.output_text)
                candidate=resolve_spans(candidate_refs,sources)
                if hr_evidence.PRIVATE.search(candidate.model_dump_json()):
                    return withheld("답변에 표시할 수 없는 정보가 있어요.","PRIVATE_DRAFT_WITHHELD",token_count=count)
            except AnswerUnavailable:
                return withheld("허용된 원문 구간을 확인하지 못해 답변을 표시하지 않았어요.","INVALID_SOURCE_SPANS_WITHHELD",token_count=count)
            except ValueError:
                return withheld("검증 가능한 답변 형식이 아니어서 원문 확인이 필요해요.","INVALID_SCHEMA_WITHHELD",token_count=count)
            if integrated:
                unverified = "연결된 원문과 답변의 조건·근거를 확인하지 못했어요."
                for attempt in range(2):
                    try:
                        draft, condition_data = finalize_grounded_summary(candidate, sources, guard_question)
                    except AnswerUnavailable as error:
                        issue = error.code
                        no_evidence = issue == "INSUFFICIENT_APPROVED_EVIDENCE_WITHHELD"
                        reason = NO_APPROVED_EVIDENCE if no_evidence else unverified
                        failure = "GROUNDED_SUMMARY_CODE_CHECK_FAILED"
                        details = dict(token_count=count, evidence_check=issue)
                    else:
                        review_input = {**answer_input, "candidate": compact_review_candidate(draft, answer_input["sources"])}
                        review_payload = {**payload,
                            "instructions": hr_prompts.read("grounded_review_compact")+integrated_constraints,
                            "input": json.dumps(review_input, ensure_ascii=False, separators=(",", ":")),
                            "text": {"format": dict(type="json_schema", name="hr_grounded_source_review",
                                                    strict=True, schema=GroundedReview.model_json_schema())}}
                        review_count = client.responses.input_tokens.count(**review_payload).input_tokens
                        if not 0 < review_count <= 12288:
                            return withheld(unverified, "REVIEW_INPUT_LIMIT", token_count=count, review_token_count=review_count)
                        reviewed = create_answer(client, review_payload, review_count, "source_comparison", 2400)
                        try:
                            verdict = GroundedReview.model_validate_json(reviewed.output_text).verdict if reviewed.status == "completed" else "unverified"
                        except ValueError:
                            verdict = "unverified"
                        _, source_failure = check_evidence(sources, during_generation=True)
                        if source_failure is not None:
                            return source_failure
                        if verdict == "supported":
                            cited = {c.source_id for p in draft.paragraphs for c in p.citations}
                            return dict(**base, **draft.model_dump(), **condition_data,
                                sources=[row for row in verified_sources if row["id"] in cited], model=model,
                                token_count=count, review_token_count=review_count, provider_calls=calls,
                                answer_method=GROUNDED_SUMMARY_METHOD,
                                semantic_review=dict(method="same_configured_model_source_comparison", verdict=verdict,
                                                     independent=False, human_approved=False),
                                quote_method="APPLICATION_RECONSTRUCTED_ORIGINAL_SPANS_NO_GENERATED_QUOTES",
                                validation="AUTOMATIC_SOURCE_COMPARISON_ID_QUOTE_NUMBER_CHECKS_NOT_HUMAN_APPROVAL")
                        issue = verdict
                        reason = NO_APPROVED_EVIDENCE if verdict == "insufficient" else unverified
                        failure = "GROUNDED_SUMMARY_SOURCE_REVIEW_WITHHELD"
                        details = dict(token_count=count, review_token_count=review_count, review_verdict=verdict)
                        if verdict in {"insufficient", "unverified"}:
                            break
                    if attempt:
                        break
                    repair_input = {**answer_input, "verification_issue": issue}
                    repair_payload = {**payload, "instructions": instructions+"\n"+hr_prompts.read("grounded_repair"),
                                      "input": json.dumps(repair_input, ensure_ascii=False, separators=(",", ":"))}
                    repair_count = client.responses.input_tokens.count(**repair_payload).input_tokens
                    if not 0 < repair_count <= 8192:
                        break
                    repaired = create_answer(client, repair_payload, repair_count, "draft_recheck", 6000)
                    _, source_failure = check_evidence(sources, during_generation=True)
                    if source_failure is not None:
                        return source_failure
                    if repaired.status != "completed":
                        break
                    try:
                        candidate = resolve_spans(SpanDraft.model_validate_json(repaired.output_text), sources)
                    except (AnswerUnavailable, ValueError):
                        break
                    if hr_evidence.PRIVATE.search(candidate.model_dump_json()):
                        return withheld("답변에 표시할 수 없는 정보가 있어요.", "PRIVATE_DRAFT_WITHHELD", token_count=repair_count)
                    count = repair_count
                return withheld(reason, failure, **details)
            code_issue=None
            try:candidate=validate(candidate,sources,guard_question)
            except AnswerUnavailable as error:code_issue=dict(reason=str(error),details=getattr(error,"repair_details",None))
            # A second source-comparison pass was introduced after observed omitted
            # exceptions and a mandatory/discretionary wording reversal. It uses
            # the SAME configured model, and is never called independent approval.
            review_input=json.loads(payload["input"])
            review_input.update(candidate=candidate_refs.model_dump(),automatic_code_issue=code_issue)
            review_input["source_clause_attention_cues"] = source_review_focus(guard_question, sources)
            # A concrete, paragraph-local diagnostic lets the comparison pass
            # repair measured quote/number failures without weakening checks.
            issues=[]
            for index, paragraph in enumerate(candidate.paragraphs):
                try:validate(Draft(status="answered",paragraphs=[paragraph.model_copy(deep=True)],missing_information=[]),sources,guard_question,check_completeness=False)
                except AnswerUnavailable as error:issues.append(dict(paragraph_index=index,reason=str(error),details=getattr(error,"repair_details",None)))
            review_input["paragraph_code_issues"]=issues
            review_instructions=instructions+"\n"+hr_prompts.read("review")
            review_payload={**payload,"instructions":review_instructions,"input":json.dumps(review_input,ensure_ascii=False)}
            review_count=client.responses.input_tokens.count(**review_payload).input_tokens
            if not 0 < review_count <= 12288:
                return withheld("필수 근거와 답변의 원문 대조가 요청 한도를 넘어 질문 범위를 좁혀야 해요.","REVIEW_INPUT_LIMIT",token_count=count,review_token_count=review_count)
            with hr_trace.stage("source_comparison"):
                reviewed=client.responses.create(**review_payload,store=False,max_output_tokens=6000)
            calls.append(dict(phase="source_comparison",token_count=review_count,usage=reviewed.usage.model_dump() if reviewed.usage else None,
                              response_id=getattr(reviewed,'id',None),provider_model=getattr(reviewed,'model',model),provider_status=reviewed.status))
        _, source_failure = check_evidence(sources, during_generation=True)
        if source_failure is not None:
            return source_failure
        if reviewed.status!="completed":
            return withheld("원문 대조가 한도 안에서 완성되지 않아 원문 확인이 필요해요.","INCOMPLETE_REVIEW_WITHHELD",token_count=count,review_token_count=review_count)
        try:
            final_refs=SpanDraft.model_validate_json(reviewed.output_text)
            draft,condition_data=finalize(resolve_spans(final_refs,sources),sources,guard_question)
        except (AnswerUnavailable,ValueError) as error:
            excerpt=source_transition_excerpt(guard_question,sources) if isinstance(error,AnswerUnavailable) and error.code=='CRITICAL_CONDITION_OMISSION' else None
            if excerpt:
                draft,condition_data=finalize(excerpt,sources,guard_question)
                return dict(**base,**draft.model_dump(),**condition_data,sources=verified_sources,model=model,
                    token_count=count,review_token_count=review_count,provider_calls=calls,
                    answer_method='ORIGINAL_TRANSITION_CLAUSE_AFTER_SUMMARY_OMISSION',model_summary_withheld=True,
                    semantic_review=dict(method='verbatim_source_fallback_and_code_checks',independent=False,human_approved=False),
                    validation='ORIGINAL_SOURCE_EXCERPT_REQUIRES_REVIEW_NOT_HUMAN_APPROVAL')
            reason=str(error) if isinstance(error,AnswerUnavailable) else "검증 가능한 답변 형식이 아니어서 원문 확인이 필요해요."
            return withheld(reason,"REJECTED_DRAFT_WITHHELD_VERIFIED_SOURCES_AVAILABLE",token_count=count,review_token_count=review_count)
        return dict(**base,**draft.model_dump(),**condition_data,sources=verified_sources,model=model,token_count=count,
            review_token_count=review_count,provider_calls=calls,usage=reviewed.usage.model_dump() if reviewed.usage else None,
            semantic_review=dict(method="same_configured_model_source_comparison",independent=False,human_approved=False),
            quote_method="APPLICATION_RECONSTRUCTED_ORIGINAL_SPANS_NO_GENERATED_QUOTES",
            validation="AUTOMATIC_SOURCE_COMPARISON_ID_QUOTE_NUMBER_CHECKS_NOT_HUMAN_APPROVAL")
    except AnswerUnavailable:
        raise
    except RateLimitError:
        raise AnswerUnavailable("GPT 제공자의 요청 한도에 도달했어요. 잠시 후 다시 요청해 주세요.", "PROVIDER_RATE_LIMITED") from None
    except APITimeoutError:
        raise AnswerUnavailable("GPT 응답 대기 시간이 길어졌어요. 잠시 후 다시 요청해 주세요.", "PROVIDER_TIMEOUT") from None
    except AuthenticationError:
        raise AnswerUnavailable("서버의 GPT 인증 설정을 확인해 주세요.", "PROVIDER_AUTHENTICATION") from None
    except Exception:
        raise AnswerUnavailable("GPT 답변을 가져오지 못했어요. 서버 연결과 지정 모델 설정을 확인해 주세요.", "PROVIDER_UNAVAILABLE") from None
