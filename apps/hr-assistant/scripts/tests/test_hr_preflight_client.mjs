import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {stripTypeScriptTypes} from 'node:module'
import {chatCalculationKind} from '../../web/src/calculations/classifyCalculation.ts'

const code=stripTypeScriptTypes(readFileSync(new URL('../../web/src/hr/api.ts',import.meta.url),'utf8'),{mode:'transform'})
const api=await import('data:text/javascript;base64,'+Buffer.from(code).toString('base64'))
function response(blocked=false){return {company:'KEPCO',human_approved:false,ktcs_applicable:false,employee_data_sent:false,
  status:blocked?'needs_review':'answered',paragraphs:[{text:blocked?'이 요청은 처리하지 않아요.':'안녕하세요!',citations:[]}],
  sources:[],provider_calls:[],missing_information:[],notice:'서비스 기본 규칙으로 처리했습니다. LLM API 호출 없음',
  answer_method:'LOCAL_RESPONSE',validation:'LOCAL_RULE_RESPONSE_NO_MODEL',
  local_response:{kind:blocked?'guardrail':'greeting',rule_id:blocked?'BLOCK_SECRET_REQUEST':'GREET_HELLO',policy_version:'hr-chat-preflight-20261117-v2',model_api_calls:0}}}

test('greetings and blocked requests show no-model provenance',async()=>{
  for(const blocked of [false,true]){
    const result=await api.checkedAnswer(response(blocked),'안녕',[])
    assert.equal(result.local_response.model_api_calls,0);assert.deepEqual(result.sources,[])
  }
})

test('service help and the new shared blocker IDs keep the no-model contract',async()=>{
  for(const id of ['BLOCK_INVALID_INPUT','BLOCK_RECORD_FALSIFICATION','BLOCK_HARMFUL_REQUEST','BLOCK_SPAM']){
    const value=response(true);value.local_response.rule_id=id
    assert.equal((await api.checkedAnswer(value,'검증 질문',[])).local_response.model_api_calls,0)
  }
  for(const id of ['HELP_CAPABILITIES','HELP_USAGE']){
    const value=response();value.local_response.kind='service';value.local_response.rule_id=id
    assert.equal((await api.checkedAnswer(value,'도움말',[])).status,'answered')
    value.local_response.kind='greeting';await assert.rejects(api.checkedAnswer(value,'도움말',[]))
  }
})
test('a local response cannot claim model use, document citations, or stored questions',async()=>{
  for(const change of [r=>r.provider_calls.push({phase:'answer'}),r=>r.local_response.model_api_calls=1,
    r=>r.local_response.rule_id='unknown',r=>r.local_response.kind='unknown',r=>r.local_response.policy_version='future',
    r=>r.status='needs_review',r=>r.sources.push({id:'fake'}),r=>r.paragraphs[0].citations.push({source_id:'fake',quote:'fake'}),
    r=>r.employee_data_sent=true,r=>r.general_response={},r=>r.retrieval={},r=>r.prompt_metadata={},r=>r.generated_text_withheld=true,
    r=>delete r.provider_calls,r=>r.paragraphs=[],r=>r.missing_information=['fake'],r=>r.source_conditions=[{}],
  ]){const value=response();change(value);await assert.rejects(api.checkedAnswer(value,'안녕',[]))}
})
test('local metadata cannot create a citation exception on another method',async()=>{
  const value=response();delete value.answer_method;await assert.rejects(api.checkedAnswer(value))
  delete value.local_response;delete value.validation;await assert.rejects(api.checkedAnswer(value))
})
test('greetings keep calculator state available for the next numeric message',()=>{
  for(const kind of ['work','leave']){
    for(const question of ['안녕','ＨＩ！','안\u200b녕','고맙습니다','고마워요','다음에 봐요','안녕히 계세요'])
      assert.equal(chatCalculationKind(question,{kind},true),null,question)
    for(const question of ['3135000원','총10시간','확인하고 계산'])assert.equal(chatCalculationKind(question,{kind},true),kind)
  }
})
