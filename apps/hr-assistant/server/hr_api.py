"""HR priorities 1-6 BFF. The cookie remains scoped to /api/benefits; no keys enter clients."""
from __future__ import annotations

from copy import deepcopy
from datetime import date
import os
import unicodedata
import secrets
import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import Field

try:
    from .benefits_api import current
    from . import benefits_api as hr_sessions
    from . import hr_policy, hr_evidence, hr_answer, hr_forms, hr_runtime, hr_source_scope, hr_conversation, hr_preflight, hr_answer_cache, hr_leave_balance
    from .hr_policy import StrictModel
    from .hr_welfare import Facts as WelfareFacts
except ImportError:
    from benefits_api import current
    import benefits_api as hr_sessions
    import hr_policy, hr_evidence, hr_answer, hr_forms, hr_runtime, hr_source_scope, hr_conversation, hr_preflight, hr_answer_cache, hr_leave_balance
    from hr_policy import StrictModel
    from hr_welfare import Facts as WelfareFacts

router = APIRouter(prefix="/api/benefits/hr", tags=["hr-domain"])
UNIFIED_PREPARED = False


def live_memory_enabled():
    return os.getenv('KLINK_HR_LIVE_561') == '1'


def memory_policy():
    return dict(enabled=live_memory_enabled(),version='hr-question-memory-v1',temporary=True,
        same_session_only=True,questions_only=True,assistant_answers_stored=False,persistent=False,
        ttl_seconds=hr_conversation.TTL_SECONDS,max_turns=hr_conversation.MAX_TURNS,
        max_chars=hr_conversation.MAX_CHARS,reset_required_on_overflow=True)


def conversation_owner(session,*,create=True):
    with hr_sessions.LOCK:
        if session.get('_invalidated'):
            raise HTTPException(401,'세션이 만료되었어요. 다시 접속해 새 대화를 시작해 주세요.')
        owner=session.get('hr_conversation_owner')
        if owner is None and create:
            owner=secrets.token_urlsafe(32)
            session['hr_conversation_owner']=owner
    if not owner:raise HTTPException(404,'대화 기억을 찾을 수 없어요. 새 대화를 시작해 주세요.')
    return owner


def memory_metadata(context,*,current_question_stored=False):
    return dict(**memory_policy(),stored_turns=context['turn_count'],stored_chars=context['total_chars'],
        remaining_turns=context['remaining_turns'],remaining_chars=context['remaining_chars'],
        overflow_requires_reset=context['overflow_requires_reset'],current_question_stored=current_question_stored)


@router.get("/capabilities")
def capabilities():
    live=live_memory_enabled()
    integrated=os.getenv('KLINK_HR_INTEGRATED')=='1'
    policy=hr_sessions.hr_data_policy.public()
    personal=policy['demo_login_enabled']
    return dict(app="KLINK_HR_DOMAIN", version="2026-11-16" if integrated else "2026-11-15" if live else "2026-11-10" if os.getenv('KLINK_HR_UNIFIED')=='1' else "2026-11-07",
        quality_version="hr-integrated-20261116" if integrated else "hr-live-561-20261115" if live else "hr-unified-20261110" if os.getenv('KLINK_HR_UNIFIED')=='1' else "hr-quality-closeout-20261107",
        integrated=integrated,integration_version='2026-11-16' if integrated else None,
        live_profile='hr-native-reviewed-20261119-v2' if os.getenv('KLINK_HR_REVIEW_EXPANSION')=='1' else 'hr-domain-connected-20261119' if os.getenv('KLINK_HR_DOMAIN_CONNECTION')=='1' else 'hr-live-561-20261115' if live else None,
        live_code_sha256=os.getenv('KLINK_LIVE_CODE_SHA') if live else None,
        direct_rule_answers_enabled=hr_answer.direct_rule_answers_enabled(),
        conversation_memory=memory_policy(),prompt_metadata=hr_answer.prompt_metadata() if live else None,
        unified=os.getenv('KLINK_HR_UNIFIED')=='1', unified_version='2026-11-10',
        unified_prepared=UNIFIED_PREPARED,
        unified_instance=os.getenv('KLINK_UNIFIED_INSTANCE'),
        unified_profile=os.getenv('KLINK_UNIFIED_PROFILE'),
        unified_data_manifest_sha256=os.getenv('KLINK_UNIFIED_DATA_SHA'),
        supabase_ingestion='HOLD' if os.getenv('KLINK_SUPABASE_HOLD')=='1' else 'NOT_VERIFIED',
        payroll_demo_reads=personal and os.getenv('KLINK_HR_DEMO_PAYROLL_READS')=='1',
        personal_login='LOCAL_PERSONAL_DEMO' if personal else 'DISABLED',personal_data_scope='SELF' if personal else 'NONE',
        personal_data_provider=policy['employee_data_provider'] or 'NOT_CONNECTED',semantic_tool_calling=False,tool_routing='code',
        retrieval_mode="hybrid" if os.getenv("KLINK_HR_RETRIEVAL") == "hybrid" else "bm25",
        question_understanding="llm" if os.getenv("KLINK_HR_INTENT_MODE") == "llm" else "off",
        source_scope="expanded" if hr_source_scope.expanded() else "baseline",
        review_domains='reclassified' if os.getenv('KLINK_HR_REVIEW_DOMAINS')=='reclassified' else 'baseline',
        demo_scope='KEPCO_REFERENCE_AND_LOCAL_EMPLOYEE_DB' if personal else None, data_mode=policy['mode'], synthetic_data_enabled=personal,
        welfare_data_source='KEPCO_ORIGINAL', welfare_personal_records_connected=personal,
        welfare_production_records_connected=False, production_ready=False)


@router.get('/unified-preflight')
def unified_preflight():
    """Warm and verify immutable HR sources before the first employee opens UI."""
    global UNIFIED_PREPARED
    if os.getenv('KLINK_HR_UNIFIED')!='1':
        raise HTTPException(404)
    try:
        research=hr_evidence.summary()
        from . import hr_vectors
        sources=hr_evidence.corpus()[0]
        index=hr_vectors.get_index(sources,hr_evidence.local_evidence.corpus_path())
        UNIFIED_PREPARED=True
        return dict(ready=True,source_count=len(sources),vector_windows=len(index.ids),
                    data_manifest_sha256=os.getenv('KLINK_UNIFIED_DATA_SHA'),
                    company='KEPCO',human_approved=False,ktcs_applicable=False,
                    new_model_calls=0,new_document_embeddings=0,supabase_ingestion='HOLD')
    except (OSError,ValueError,KeyError):
        UNIFIED_PREPARED=False
        raise HTTPException(503,'통합 인사 자료와 검색 파일의 검증을 완료하지 못했어요.') from None


@router.get('/domain-connection')
def domain_connection(session=Depends(current)):
    from . import hr_live_data
    profile=hr_live_data.connection_profile()
    if profile is None:raise HTTPException(404,'인사 도메인 전체 연결이 적용되기 전입니다.')
    try:
        package=profile.package()
        return dict(company='KEPCO',human_approved=False,ktcs_applicable=False,
            summary=package['counts'],results=package['catalog'],source_body_modified=False,
            review_excerpts_used_for_generation=False,supabase_ingestion='HOLD')
    except (OSError,ValueError,KeyError):raise HTTPException(503,'인사 도메인 연결의 원문 검증 상태를 확인해야 해요.') from None


def catalog(session: dict) -> list[dict]:
    from . import hr_welfare
    return hr_welfare.catalog(session)


def plans(session: dict, cards: list[dict]) -> list[dict]:
    state, by_id = hr_runtime.state(session), {c["id"]: c for c in cards}
    for plan in list(state["plans"].values()):
        if plan["benefit_id"] not in by_id:
            state["plans"].pop(plan["id"], None)
            continue
        card = by_id.get(plan["benefit_id"])
        if not card or card["policy_sha256"] != plan["policy_sha256"] or plan["conditions_revision"] != state["revision"] or card["status"] != "eligible":
            if not plan["stale"]:
                hr_runtime.record("plan_stale")
            plan.update(stale=True, checked=[])
    return deepcopy(list(state["plans"].values()))


@router.get("/catalog")
def recommendations(response: Response, session=Depends(current)):
    from . import hr_welfare
    response.headers['Cache-Control']='no-store'
    return hr_welfare.catalog_response(session)


@router.post("/catalog")
def compare_welfare_conditions(facts: WelfareFacts, response: Response, session=Depends(current)):
    from . import hr_welfare
    if session.get('mode') != 'reference':
        raise HTTPException(403, '한전 원문 조회에서 본인 입력 조건을 비교할 수 있어요.')
    hr_runtime.limit('welfare_reference_compare',str(id(session)),30,60)
    response.headers['Cache-Control']='no-store'
    return hr_welfare.catalog_response(session,facts=facts)


@router.get("/welfare/connection")
def welfare_connection():
    from . import hr_welfare_company
    return JSONResponse(hr_welfare_company.connection(), headers={"Cache-Control": "no-store"})


@router.get("/welfare/company-sources/{policy_id}/{policy_sha256}")
def welfare_company_source(policy_id: str, policy_sha256: str, session=Depends(current)):
    from . import hr_welfare_company
    if session["mode"] != "supabase":
        raise HTTPException(403, "회사 계정으로 로그인한 직원만 이 규정을 볼 수 있어요.")
    return Response(hr_welfare_company.company_source(policy_id, policy_sha256), media_type="text/plain",
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/evidence")
def evidence(q: str = "병가", session=Depends(current)):
    if session["mode"] not in {"reference", "demo"}:
        raise HTTPException(403, "KTcs 직원용 승인 원문·자료 접근권한은 연결 전이에요.")
    if not 2 <= len(q.strip()) <= 500 or hr_evidence.PRIVATE.search(q):
        raise HTTPException(422, "개인정보나 키 없이 일반적인 인사 업무 검색어를 입력해 주세요.")
    try:
        return dict(**hr_evidence.summary(), results=hr_evidence.search(q, limit=5))
    except (OSError, ValueError, KeyError):
        raise HTTPException(503, "허용된 인사 원문을 확인하지 못했어요.") from None


@router.get("/sources/{source_id}")
def source(source_id: str, session=Depends(current)):
    if session["mode"] not in {"reference", "demo"}:
        raise HTTPException(403, "직원 자료 접근권한이 연결 전이에요.")
    try:
        if source_id.startswith('UP-'):
            from . import hr_pdf_rag
            return hr_pdf_rag.source(hr_pdf_rag.owner(session),source_id)
        row = hr_evidence.source(source_id)
    except (OSError, ValueError, KeyError):
        row = None
    if not row:
        raise HTTPException(404, "허용된 인사 원문이 아니거나 본문이 변경됐어요.")
    return row


@router.get("/review-evidence")
def review_evidence(q: str, category: Literal['hr_candidates','hr','non_hr','mixed','needs_review','all']='hr_candidates',session=Depends(current)):
    if session['mode'] not in {'reference', 'demo'}:
        raise HTTPException(403, '추가 검토 원문은 한전 공개자료 체험에서만 확인해요.')
    if not 2 <= len(q.strip()) <= 500 or hr_evidence.PRIVATE.search(unicodedata.normalize('NFKC',q)):
        raise HTTPException(422, '개인정보나 키 없이 일반 인사 검색어를 입력해 주세요.')
    try:
        return dict(company='KEPCO', ktcs_applicable=False, human_approved=False,
            answer_eligible=False, used_for_generation=False, method='source_only_fts5_bm25',
            supplemental_method='hr_native_review_20261119' if os.getenv('KLINK_HR_REVIEW_EXPANSION')=='1' else 'hr_domain_connection_20261119' if os.getenv('KLINK_HR_DOMAIN_CONNECTION')=='1' else 'verified_live_561_scope_holds' if live_memory_enabled() else 'verified_unified_scope_holds' if os.getenv('KLINK_HR_UNIFIED')=='1' else None,
            domain_filter=category,domain_separation_enabled=os.getenv('KLINK_HR_REVIEW_DOMAINS')=='reclassified',
            notice='파일·문자 위치 대조만 통과한 추가 검토 원문입니다. 업무 범위·표 구조·적용 대상 확인이 남아 답변 근거로 사용하지 않습니다.',
            results=hr_evidence.review_search(q,category=category))
    except (OSError,ValueError,KeyError):
        raise HTTPException(503, '추가 검토 원문의 검증 기록을 확인하지 못했어요.') from None


class Question(StrictModel):
    question: str = Field(min_length=2, max_length=500)
    conversation_id: str | None = Field(default=None,description='같은 세션에서 발급받은 임시 대화 UUID')
    document_ids: list[Annotated[str,Field(pattern=r'^[a-f0-9]{32}$')]] = Field(default_factory=list,max_length=3)


def local_answer(payload, session):
    local = hr_preflight.decide(payload.question)
    if local:
        hr_runtime.limit('chat_local', str(id(session)), 30, 60)
        result = local.response()
        if payload.conversation_id is not None:
            if not live_memory_enabled():
                raise HTTPException(404, '현재 대화 기억을 사용할 수 없어요. 새 대화를 시작해 주세요.')
            try:
                with hr_sessions.LOCK:
                    owner = conversation_owner(session, create=False)
                    conversation_id, context = hr_conversation.STORE.context(owner, payload.conversation_id)
                result.update(conversation_id=conversation_id, conversation_memory=memory_metadata(context))
            except hr_conversation.ConversationUnavailable as error:
                raise HTTPException(error.status_code, error.reason, headers={'X-Klink-Conversation-Error':error.code}) from None
        return result
    return None


def cache_observe(question, context=None):
    try:
        return hr_answer_cache.CACHE.observe(question, context)
    except (OSError, ValueError, KeyError, sqlite3.Error):
        return 0


def _cached_answer(payload, session):
    if payload.document_ids or not hr_answer_cache.enabled() or hr_preflight.decide(payload.question):
        return None
    try:
        context = None
        if payload.conversation_id is not None:
            if not live_memory_enabled():
                raise HTTPException(404, '현재 대화 기억을 사용할 수 없어요. 새 대화를 시작해 주세요.')
            with hr_sessions.LOCK:
                context = hr_conversation.STORE.context(conversation_owner(session, create=False), payload.conversation_id)[1]
            if context['overflow_requires_reset'] or len(payload.question) > context['remaining_chars']:
                return None
        result = hr_answer_cache.CACHE.lookup(payload.question, context)
        if result is None:
            return None
        hr_runtime.limit('answer_cache', str(id(session)), 30, 60)
        if live_memory_enabled():
            with hr_sessions.LOCK:
                owner = conversation_owner(session)
                cid, latest = hr_conversation.STORE.context(owner, payload.conversation_id)
                if latest['overflow_requires_reset'] or len(payload.question) > latest['remaining_chars'] or not hr_answer_cache.context_safe(payload.question, latest):
                    return None
                updated = hr_conversation.STORE.append(owner, cid, payload.question, result)
            result.update(conversation_id=cid, conversation_memory=memory_metadata(updated, current_question_stored=True),
                conversation_context=dict(status='new_topic' if latest['history'] else 'none', history_turns=latest['turn_count'], used_turns=[],
                    assistant_answers_used=False, history_as_evidence=False, current_question_preserved=True))
        frequency = cache_observe(payload.question, context)
        if frequency:
            result['cache']['frequency'] = frequency
        return result
    except hr_conversation.ConversationUnavailable as error:
        raise HTTPException(error.status_code,error.reason,headers={'X-Klink-Conversation-Error':error.code}) from None
    except (OSError, ValueError, KeyError, sqlite3.Error, hr_answer.AnswerUnavailable):
        return None


def cached_answer(payload, session):
    if not hr_answer_cache.enabled() or hr_preflight.decide(payload.question):
        return None
    with hr_runtime.LOCK:
        state = hr_runtime.state(session)
        if state['answering']:
            raise HTTPException(429, '이전 답변이 끝난 뒤 다시 요청해 주세요.')
        state['answering'] = True
    try:
        return _cached_answer(payload, session)
    finally:
        with hr_runtime.LOCK:
            state['answering'] = False


@router.get('/answer-cache')
def cache_catalog(session=Depends(current)):
    if session['mode'] not in {'reference', 'demo'}:
        raise HTTPException(409, '승인된 조직 접근권한 연결 후 제공해요.')
    try:
        return hr_answer_cache.CACHE.catalog()
    except (OSError, ValueError, KeyError, sqlite3.Error, hr_answer.AnswerUnavailable):
        raise HTTPException(503, '자주 찾는 답변의 원문을 확인하지 못했어요.') from None


@router.post('/answer-cache/lookup')
def cache_lookup(payload: Question, session=Depends(current)):
    if session['mode'] not in {'reference', 'demo'}:
        raise HTTPException(409, '승인된 조직 접근권한 연결 후 제공해요.')
    hr_runtime.limit('cache_probe', str(id(session)), 60, 60)
    result = cached_answer(payload, session)
    return dict(hit=result is not None, answer=result)


class ChatPreflight(Question):
    question: str = Field(min_length=1, max_length=500)


@router.get('/chat-guardrails')
def chat_guardrails(session=Depends(current)):
    if session['mode'] not in {'reference', 'demo'}:
        raise HTTPException(409,'승인된 조직 접근권한 연결 후 제공해요.')
    return hr_preflight.policy()


@router.post('/chat-preflight')
def chat_preflight(payload: ChatPreflight, response: Response, session=Depends(current)):
    if session['mode'] not in {'reference', 'demo'}:
        raise HTTPException(409, '승인된 조직 접근권한 연결 후 제공해요.')
    result = local_answer(payload, session)
    response.headers.update(hr_preflight.LOCAL_HEADERS)
    reply = dict(hit=result is not None, answer=result)
    if result is None:
        if scoped := hr_preflight.hr_scope.screen(payload.question).hr_question:
            reply['hr_question'] = scoped
    return reply


@router.post('/leave-balance')
def leave_balance(payload: hr_leave_balance.Query, session=Depends(current)):
    if session['mode'] not in {'reference', 'demo'}:
        raise HTTPException(409,'직원 연차 원장은 승인된 조직 계정 연결 후 조회할 수 있어요.')
    hr_runtime.limit('leave_balance',str(id(session)),30,60)
    try:
        from . import hr_identity
        hr_identity.authorize(session,payload.data_query)
        value=hr_leave_balance.lookup(payload,lambda query:hr_identity.fetch(session,query))
        value.update(provider='LOCAL_PERSONAL_SYNTHETIC',access_scope='SELF',identity_bound=True)
    except hr_leave_balance.calculation_data.DataUnavailable as error:
        raise HTTPException(503,str(error)) from None
    except (ValueError,KeyError,TypeError):
        raise HTTPException(503,'연차 원장의 값과 적용 기간을 확인하지 못했어요. 잔여일수를 추정하지 않았어요.') from None
    return JSONResponse(value,headers={'Cache-Control':'no-store','X-Klink-Execution-Mode':'db-lookup','X-Klink-LLM-Calls':'0'})


@router.post("/answer")
def answer(payload: Question, session=Depends(current)):
    if session["mode"] not in {"reference", "demo"}:
        raise HTTPException(409, "직원 질문은 승인된 KTcs 자료와 조직 접근권한 연결 후 제공해요.")
    result = local_answer(payload, session)
    if result is not None:
        return result
    payload = payload.model_copy(update={'question': hr_preflight.hr_scope.employee_question(payload.question)})
    result = cached_answer(payload, session)
    if result is not None:
        return result
    if hr_evidence.PRIVATE.search(unicodedata.normalize('NFKC',payload.question)):
        raise HTTPException(422, "개인정보나 키 없이 일반적인 인사 업무 질문을 입력해 주세요.")
    provider=None
    if payload.document_ids:
        from . import hr_pdf_rag
        try:
            provider=hr_pdf_rag.Evidence(hr_pdf_rag.owner(session),payload.document_ids)
        except ValueError:
            raise HTTPException(409,'업로드한 PDF의 원문·벡터 연결을 확인하지 못했어요. 다시 처리해 주세요.') from None
    generate_options={'evidence_provider':provider} if provider else {}
    hr_runtime.limit("answer", str(id(session)), 3, 60)
    with hr_runtime.LOCK:
        state = hr_runtime.state(session)
        if state["answering"]:
            raise HTTPException(429, "이전 답변이 끝난 뒤 다시 요청해 주세요.")
        state["answering"] = True
    try:
        context = None
        if not live_memory_enabled():
            if payload.conversation_id is not None:
                raise HTTPException(404,'현재 대화 기억을 사용할 수 없어요. 새 대화를 시작해 주세요.')
            if not provider:cache_observe(payload.question)
            result=hr_answer.generate(payload.question,**generate_options)
            try:
                if not provider:hr_answer_cache.CACHE.remember(payload.question, result)
            except (OSError,ValueError,KeyError,sqlite3.Error,hr_answer.AnswerUnavailable):
                pass
        else:
            with hr_sessions.LOCK:
                owner=conversation_owner(session)
                conversation_id,context=hr_conversation.STORE.context(owner,payload.conversation_id)
                scopes=session.setdefault('_pdf_answer_scopes',{})
                scope=tuple(sorted(payload.document_ids))
                previous_scope=scopes.get(conversation_id,())
                if previous_scope!=scope and context['turn_count']:
                    raise HTTPException(409,'질문할 자료를 바꾼 뒤에는 새 대화를 시작해 주세요.')
                scopes[conversation_id]=scope
                if len(scopes)>32:
                    for stale in list(scopes)[:-32]:scopes.pop(stale,None)
            if context['overflow_requires_reset'] or len(payload.question)>context['remaining_chars']:
                overflow={**context,'overflow_requires_reset':True}
                return dict(company='USER_UPLOAD' if provider else 'KEPCO',ktcs_applicable=False,human_approved=False,employee_data_sent=False,
                    status='needs_review',paragraphs=[],sources=[],provider_calls=[],
                    missing_information=['이 대화의 임시 기억 범위에 도달했어요. 새 대화를 시작해 질문해 주세요.'],
                    notice='한전 공개 참고자료이며 KTCS 현행 규정·최종 승인이 아닙니다.',
                    **({'retrieval':provider.summary()} if provider else {}),
                    validation='CONVERSATION_RESET_REQUIRED',conversation_id=conversation_id,
                    conversation_memory=memory_metadata(overflow),prompt_metadata=hr_answer.prompt_metadata())
            if not provider:cache_observe(payload.question, context)
            result=hr_answer.generate(payload.question,conversation_context=context,**generate_options)
            try:
                if not provider:hr_answer_cache.CACHE.remember(payload.question, result, context)
            except (OSError,ValueError,KeyError,sqlite3.Error,hr_answer.AnswerUnavailable):
                pass  # Cache failure cannot turn a verified fresh answer into an outage.
            if (not isinstance(result,dict) or result.get('status') not in {'answered','needs_review'} or
                result.get('company')!=('USER_UPLOAD' if provider else 'KEPCO') or result.get('human_approved') is not False or
                result.get('ktcs_applicable') is not False or not isinstance(result.get('paragraphs'),list) or
                (result['status']=='answered' and not result['paragraphs']) or
                (result.get('generated_text_withheld') is True and result['paragraphs'])):
                raise ValueError('Unvalidated conversation result')
            remember=(result.get('answer_method') not in {'GENERAL_CONVERSATION', hr_preflight.METHOD} and
                (bool(result['paragraphs'])
                or result.get('validation') in {'QUESTION_CLARIFICATION_REQUIRED','OUTSIDE_HR_SCOPE'}))
            with hr_sessions.LOCK:
                if conversation_owner(session,create=False)!=owner:
                    raise HTTPException(401,'대화 세션을 다시 확인해 주세요.')
                updated=hr_conversation.STORE.append(owner,conversation_id,payload.question,result) if remember else context
            result={**result,'conversation_id':conversation_id,'conversation_memory':memory_metadata(updated,current_question_stored=remember)}
        hr_runtime.record("answer_checked")
        return result
    except hr_conversation.ConversationUnavailable as error:
        raise HTTPException(error.status_code,error.reason,headers={'X-Klink-Conversation-Error':error.code}) from None
    except hr_answer.AnswerUnavailable as error:
        hr_runtime.record("answer_rejected")
        raise HTTPException(429 if error.code == "PROVIDER_RATE_LIMITED" else 503, str(error), headers={"X-Klink-RAG-Failure": error.code}) from None
    except (OSError, ValueError, KeyError):
        hr_runtime.record("answer_rejected")
        raise HTTPException(503, "근거와 인용을 확인한 인사 답변을 가져오지 못했어요. 질문 범위·허용 원문·서버 설정을 확인해 주세요.") from None
    finally:
        with hr_runtime.LOCK:
            state["answering"] = False


@router.delete('/conversations/{conversation_id}',status_code=204)
def delete_conversation(conversation_id: str,session=Depends(current)):
    if session['mode'] not in {'reference', 'demo'}:
        raise HTTPException(409,'직원 대화는 승인된 자료와 조직 접근권한 연결 후 제공해요.')
    try:
        with hr_sessions.LOCK:
            hr_conversation.STORE.delete(conversation_owner(session,create=False),conversation_id)
    except hr_conversation.ConversationUnavailable as error:
        raise HTTPException(error.status_code,error.reason) from None


@router.get("/forms")
def forms(session=Depends(current)):
    try:
        return dict(forms=hr_forms.listing(), company="KTCS", actual_submission_enabled=False)
    except (OSError, ValueError):
        raise HTTPException(503, "양식의 출처·승인·파일 무결성을 확인하지 못했어요.") from None


@router.get("/forms/{form_id}/download")
def download(form_id: str, session=Depends(current)):
    if session["mode"] != "supabase":
        raise HTTPException(403, "회사 양식은 인가된 직원 계정에서만 내려받을 수 있어요.")
    try:
        item = hr_forms.verified().get(form_id)
    except (OSError, ValueError):
        item = None
    if not item:
        raise HTTPException(409, "승인된 회사 공식 빈 양식이 연결되지 않았어요.")
    return FileResponse(item[1], filename=item[0].filename, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


class Prepare(StrictModel):
    conditions_revision: str = Field(min_length=8, max_length=100)
    policy_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


@router.get("/preparations")
def preparations(session=Depends(current)):
    return dict(plans=plans(session, catalog(session)), actual_submission_enabled=False)


@router.post("/preparations/{benefit_id}")
def prepare(benefit_id: str, payload: Prepare, session=Depends(current)):
    cards, state = catalog(session), hr_runtime.state(session)
    card = next((c for c in cards if c["id"] == benefit_id), None)
    if not card:
        raise HTTPException(404, "혜택을 찾을 수 없어요.")
    if payload.conditions_revision != state["revision"] or payload.policy_sha256 != card["policy_sha256"]:
        raise HTTPException(409, "추천 조건이나 규정이 변경됐어요. 최신 내용을 다시 확인해 주세요.")
    with hr_runtime.LOCK:
        existing = next((p for p in state["plans"].values() if p["benefit_id"] == benefit_id), None)
        if existing and (existing["stale"] or existing["policy_sha256"] != card["policy_sha256"] or existing["conditions_revision"] != state["revision"]):
            state["plans"].pop(existing["id"], None)
            existing = None
        item = existing or dict(id=secrets.token_urlsafe(16), benefit_id=benefit_id, title=card["title"],
            policy_sha256=card["policy_sha256"], policy_version=card["policy_version"], conditions_revision=state["revision"],
            checklist=card["checklist"], checked=[], stale=card["status"] != "eligible", submitted=False, form_id=card["form_id"])
        state["plans"][item["id"]] = item
    hr_runtime.record("plan_created")
    return deepcopy(item)


class Check(StrictModel):
    index: int = Field(strict=True, ge=0, le=24)
    checked: bool = Field(strict=True)


@router.patch("/preparations/{plan_id}")
def check(plan_id: str, payload: Check, session=Depends(current)):
    plans(session, catalog(session))
    state = hr_runtime.state(session)
    with hr_runtime.LOCK:
        item = state["plans"].get(plan_id)
        if not item:
            raise HTTPException(404, "본인의 준비 목록을 찾을 수 없어요.")
        if item["stale"] or payload.index >= len(item["checklist"]):
            raise HTTPException(409, "최신 조건과 규정으로 준비 목록을 다시 만들어 주세요.")
        selected = set(item["checked"])
        selected.add(payload.index) if payload.checked else selected.discard(payload.index)
        item["checked"] = sorted(selected)
        return deepcopy(item)


@router.delete("/preparations/{plan_id}", status_code=204)
def remove(plan_id: str, session=Depends(current)):
    with hr_runtime.LOCK:
        if not hr_runtime.state(session)["plans"].pop(plan_id, None):
            raise HTTPException(404, "본인의 준비 목록을 찾을 수 없어요.")


@router.post("/preparations/{plan_id}/submit")
def submit(plan_id: str, session=Depends(current)):
    if not any(p["id"] == plan_id for p in plans(session, catalog(session))):
        raise HTTPException(404, "본인의 준비 목록을 찾을 수 없어요.")
    raise HTTPException(409, "실제 신청·결재 연결과 최종 권한 검증이 완료되지 않았어요. 제출된 내용은 없습니다.")


class Preference(StrictModel):
    enabled: bool = Field(strict=True)


@router.put("/reminders")
def reminder_preference(payload: Preference, session=Depends(current)):
    with hr_runtime.LOCK:
        state = hr_runtime.state(session)
        state["reminders"] = payload.enabled
        if not payload.enabled:
            state["snapshot"] = None
    hr_runtime.record("reminders_changed")
    return dict(enabled=payload.enabled, delivery="in_app_only", external_notifications_sent=False)


@router.get("/updates")
def updates(session=Depends(current)):
    cards, state, day = catalog(session), hr_runtime.state(session), hr_policy.today()
    plans(session, cards)
    with hr_runtime.LOCK:
        if not state["reminders"]:
            return dict(enabled=False, updates=[], external_notifications_sent=False)
        previous, current_state, items = state["snapshot"] or {}, {}, []
        for c in cards:
            value = dict(status=c["status"], policy_sha256=c["policy_sha256"], deadline=c["deadline"])
            current_state[c["id"]] = value
            if c["id"] in previous and previous[c["id"]] != value:
                items.append(dict(benefit_id=c["id"], kind="conditions_or_policy_changed", message="규정 또는 내 조건이 변경돼 다시 확인이 필요해요."))
            if c["deadline"] and c["status"] != "ineligible" and 0 <= (date.fromisoformat(c["deadline"])-day).days <= 14:
                items.append(dict(benefit_id=c["id"], kind="deadline", message="신청 마감이 가까워요. 최신 조건과 일정을 확인해 주세요."))
        for removed in previous.keys()-current_state.keys():
            items.append(dict(benefit_id=removed, kind="policy_removed", message="이전에 안내한 규정을 현재 목록에서 확인할 수 없어요."))
        state["snapshot"] = current_state
    return dict(enabled=True, updates=items, synthetic=False, data_source='KEPCO_ORIGINAL', external_notifications_sent=False)


@router.get("/readiness")
def readiness(session=Depends(current)):
    try:
        policies, approvals = hr_policy.registry()
        approved = sum(not hr_policy.approval_gates(p, approvals, "KTCS", hr_policy.today()) for p in policies)
        registry_valid = True
    except (OSError, ValueError):
        approved, registry_valid = 0, False
    try:
        official = len(hr_forms.verified())
    except (OSError, ValueError):
        official = 0
    try:
        research = hr_evidence.summary()
    except (OSError, ValueError, KeyError):
        research = dict(source_count=0, company="KEPCO", ktcs_applicable=False)
    if os.getenv('KLINK_HR_REVIEW_DOMAINS')=='reclassified':
        try:
            from . import hr_review_domains
            research['domain_review']=hr_review_domains.counts()
        except (OSError,ValueError):
            research['domain_review']=dict(available=False,classification_human_approved=False)
    gates = [dict(priority=1, ready=approved>0 and registry_valid, code="APPROVED_KTCS_RULES", message="승인된 현행 KTcs 규정과 조건·예외 검토가 필요해요."),
        dict(priority=2, ready=False, code="LIVE_EMPLOYEE_AUTH_RLS", message="실제 직원 계정·본인 저장·사용자 간 RLS 검증이 필요해요."),
        dict(priority=3, ready=False, code="KTCS_APPROVED_KNOWLEDGE", message="한국전력 참고 원문과 실제 KTcs 승인 원문을 구분해야 해요."),
        dict(priority=4, ready=False, code="OFFICIAL_FORMS_AND_SUBMISSION", message="회사 공식 양식과 실제 신청·결재 연결이 필요해요."),
        dict(priority=5, ready=False, code="APPROVED_CHANGE_AND_DELIVERY", message="승인된 규정·HR 변경 연동 및 운영 알림 검증이 필요해요."),
        dict(priority=6, ready=False, code="OPERATIONS_ACCEPTANCE", message="조직 인증·보존기간·감사·복구와 독립 검증이 필요해요.")]
    return dict(production_ready=all(g["ready"] for g in gates), gates=gates, approved_policy_count=approved,
        official_form_count=official, research=research, rule_registry_valid=registry_valid,
        session_access_ttl_seconds=3600, expired_session_purge_interval_seconds=60, profile_question_or_key_logged=False, aggregate_events=hr_runtime.aggregate(),
        actual_submission_enabled=False, note="기술적 구현과 조직의 운영 승인·실연결 검증은 별도입니다.")
