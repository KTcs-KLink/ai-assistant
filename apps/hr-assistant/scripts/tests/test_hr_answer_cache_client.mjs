import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {stripTypeScriptTypes} from 'node:module'
import {createHash} from 'node:crypto'

const code=stripTypeScriptTypes(readFileSync(new URL('../../web/src/hr/api.ts',import.meta.url),'utf8'),{mode:'transform'})
const api=await import('data:text/javascript;base64,'+Buffer.from(code).toString('base64'))
function answer(){
  const text='제17조 지급일: 매월 25일에 지급합니다.',now=Date.now()/1000
  return {company:'KEPCO',human_approved:false,ktcs_applicable:false,employee_data_sent:false,status:'answered',
    paragraphs:[{text,citations:[{source_id:'sample',quote:text}]}],missing_information:[],
    sources:[{id:'sample',text,sha256:createHash('sha256').update(text).digest('hex'),company:'KEPCO',
      ktcs_applicable:false,human_approved:false,answer_eligible:true,review_only:false,source_mapping_verified:true}],
    notice:'한전 공개 참고 원문입니다.',provider_calls:[],quote_method:'APPLICATION_RECONSTRUCTED_ORIGINAL_SPANS_NO_GENERATED_QUOTES',
    answer_method:'CACHED_SOURCE_ANSWER',validation:'CACHED_SOURCE_RECHECKED_NO_MODEL_NOT_HUMAN_APPROVAL',
    cache:{hit:true,version:'hr-source-answer-cache-20261117-v2',key_sha256:'a'.repeat(64),scope_sha256:'b'.repeat(64),
      origin_method:'CURATED_FAQ_NATURAL_LANGUAGE',created_at:now-5,expires_at:now+86395,frequency:3,model_api_calls:0,source_rechecked:true,match:'curated_alias'}}
}
test('a cached regulation answer still requires real citations and body hashes',async()=>{
  const result=await api.checkedAnswer(answer(),'정기 급여 지급일은 언제인가요?',[])
  assert.equal(result.cache.model_api_calls,0);assert.equal(result.paragraphs[0].citations.length,1)
})
test('stale, source-free, private, and model-using cache claims are rejected',async()=>{
  for(const change of [r=>r.cache.expires_at=Date.now()/1000-1,r=>r.cache.created_at=Date.now()/1000+200,
    r=>r.cache.expires_at+=86401,r=>r.cache.source_rechecked=false,r=>r.cache.model_api_calls=1,
    r=>r.cache.version='unknown',r=>r.cache.version='hr-source-answer-cache-20261116-v1',r=>r.cache.key_sha256='bad',r=>r.cache.frequency=0,
    r=>r.sources=[],r=>r.sources[0].sha256='c'.repeat(64),r=>r.sources[0].review_only=true,
    r=>r.sources[0].human_approved=true,r=>r.paragraphs[0].citations=[],r=>r.paragraphs[0].citations[0].quote='invented quote',
    r=>r.provider_calls=[{phase:'draft'}],r=>r.generated_text_withheld=true,r=>r.condition_review_required=['unknown'],
    r=>r.employee_data_sent=true,r=>r.cache.origin_method='GENERAL_CONVERSATION',r=>r.retrieval={},
  ]){const value=answer();change(value);await assert.rejects(api.checkedAnswer(value,'정기 급여 지급일은 언제인가요?',[]))}
})
test('cache metadata cannot bypass validation on a normal answer',async()=>{
  const value=answer();value.answer_method='SOURCE_EXTRACTED_FACTS';await assert.rejects(api.checkedAnswer(value))
})
test('profanity replies are local guardrail responses',async()=>{
  const result=await api.checkedAnswer({company:'KEPCO',human_approved:false,ktcs_applicable:false,employee_data_sent:false,
    status:'needs_review',paragraphs:[{text:'욕설 표현을 빼고 질문해 주세요.',citations:[]}],sources:[],provider_calls:[],
    missing_information:[],notice:'서비스 기본 응답',answer_method:'LOCAL_RESPONSE',validation:'LOCAL_RULE_RESPONSE_NO_MODEL',
    local_response:{kind:'guardrail',rule_id:'BLOCK_PROFANITY',policy_version:'hr-chat-preflight-20261123-v3',model_api_calls:0}},'씨발',[])
  assert.equal(result.local_response.rule_id,'BLOCK_PROFANITY')
})
