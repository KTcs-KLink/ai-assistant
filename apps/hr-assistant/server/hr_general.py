"""Configured OpenAI general conversation, explicitly without document evidence."""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from . import benefit_explanation, hr_evidence, hr_prompts

METHOD = 'GENERAL_CONVERSATION'
VALIDATION = 'GENERAL_MODEL_RESPONSE_NO_DOCUMENT_SOURCES'
NOTICE = '일반 지식에 기반한 대화 답변입니다. 규정 문서·직원 DB·실시간 자료를 조회하지 않았습니다.'


class GeneralUnavailable(Exception):
    pass


def requires_hr_sources(question):
    """Keep actual HR rules/data sourced without treating '교육' as HR by itself."""
    return bool(hr_evidence.is_hr_question(question) and re.search(
        r'규정|지침|취업규칙|우리\s*회사|사내|연차|급여|월급|임금|수당|병가|휴직|근태|출퇴근|퇴직금|'
        r'근로계약|근로시간|채용.{0,12}자격|교육발령|교육신청|교육이수|인사발령|인사평가',question))


class GeneralDraft(BaseModel):
    model_config = ConfigDict(extra='forbid')
    status: Literal['answered', 'needs_review']
    paragraphs: list[str] = Field(min_length=1, max_length=4)
    missing_information: list[str] = Field(max_length=4)


def validate(draft):
    values=draft.paragraphs+draft.missing_information
    if (any(not 1<=len(text.strip())<=1500 for text in values)
            or hr_evidence.PRIVATE.search(unicodedata.normalize('NFKC',draft.model_dump_json()))
            or (draft.status=='needs_review' and not draft.missing_information)
            or (draft.status=='answered' and draft.missing_information)):
        raise GeneralUnavailable('일반 대화 답변의 형식과 표시 범위를 확인하지 못했어요.')
    return draft


def generate(question):
    if (not isinstance(question,str) or not 2<=len(question.strip())<=500
            or hr_evidence.PRIVATE.search(unicodedata.normalize('NFKC',question))):
        raise GeneralUnavailable('개인정보나 인증 정보 없이 질문해 주세요.')
    key,model=benefit_explanation.settings()
    if not key or not model:
        raise GeneralUnavailable('서버의 지정 모델 설정을 확인해야 해요.')
    payload=dict(model=model,instructions=hr_prompts.read('general'),
        input=json.dumps(dict(question=question,source_basis='MODEL_KNOWLEDGE_NO_RETRIEVAL',
            live_information_available=False,employee_data_available=False),ensure_ascii=False),
        text={'format':dict(type='json_schema',name='hr_general_conversation',strict=True,
                            schema=GeneralDraft.model_json_schema())},truncation='disabled')
    from openai import OpenAI
    try:
        with OpenAI(api_key=key,timeout=45,max_retries=0) as client:
            count=client.responses.input_tokens.count(**payload).input_tokens
            if not 0<count<=4096:
                raise GeneralUnavailable('일반 대화의 입력 범위를 좁혀 주세요.')
            result=client.responses.create(**payload,store=False,max_output_tokens=2200)
        if result.status!='completed':
            raise GeneralUnavailable('일반 대화 답변이 완성되지 않았어요. 다시 질문해 주세요.')
        draft=validate(GeneralDraft.model_validate_json(result.output_text))
        return dict(**draft.model_dump(exclude={'paragraphs'}),
            paragraphs=[dict(text=text,citations=[]) for text in draft.paragraphs],sources=[],
            source_conditions=[],condition_review_required=[],notice=NOTICE,answer_method=METHOD,
            validation=VALIDATION,general_response=dict(basis='MODEL_KNOWLEDGE_NO_RETRIEVAL',
                live_information_verified=False,employee_data_used=False),
            model=model,provider_calls=[dict(phase='general_response',token_count=count,
                response_id=getattr(result,'id',None),provider_model=getattr(result,'model',model),
                provider_status=result.status,usage=result.usage.model_dump() if result.usage else None)])
    except GeneralUnavailable:
        raise
    except Exception:
        raise GeneralUnavailable('일반 대화 답변을 가져오지 못했어요. 잠시 후 다시 질문해 주세요.') from None
