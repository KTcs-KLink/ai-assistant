import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {stripTypeScriptTypes} from 'node:module'
import {chatCalculationKind} from '../../web/src/calculations/classifyCalculation.ts'

const code=stripTypeScriptTypes(readFileSync(new URL('../../web/src/hr/api.ts',import.meta.url),'utf8'),{mode:'transform'})
const api=await import('data:text/javascript;base64,'+Buffer.from(code).toString('base64'))
function response(){return {company:'KEPCO',human_approved:false,ktcs_applicable:false,employee_data_sent:false,
  status:'answered',paragraphs:[{text:'안녕하세요!',citations:[]}],sources:[],missing_information:[],notice:'일반 지식 기반 답변입니다.',
  answer_method:'GENERAL_CONVERSATION',validation:'GENERAL_MODEL_RESPONSE_NO_DOCUMENT_SOURCES',
  general_response:{basis:'MODEL_KNOWLEDGE_NO_RETRIEVAL',live_information_verified:false,employee_data_used:false},
  provider_calls:[{phase:'question_understanding'},{phase:'general_response'}],
  prompt_metadata:{version:'test-v4',prompts:Object.fromEntries(['intent','answer','review','memory'].map(name=>[name,{sha256:'a'.repeat(64)}])),general_prompt_sha256:'b'.repeat(64)}}}

test('general response is displayed without document citations',async()=>{
  const answer=await api.checkedAnswer(response(),'안녕',[])
  assert.equal(answer.answer_method,'GENERAL_CONVERSATION');assert.equal(answer.sources.length,0)
})

test('general response cannot claim document or employee evidence',async()=>{
  for(const change of [
    r=>r.sources.push({id:'invented'}),r=>r.paragraphs[0].citations.push({source_id:'invented',quote:'fake'}),
    r=>r.general_response.employee_data_used=true,r=>r.general_response.live_information_verified=true,
    r=>r.employee_data_sent=true,r=>delete r.prompt_metadata.general_prompt_sha256,
    r=>r.provider_calls.pop(),r=>r.source_conditions=[{}],
  ]){const value=response();change(value);await assert.rejects(api.checkedAnswer(value,'안녕',[]))}
})

test('unlabelled citation-free answer remains rejected',async()=>{
  const value=response();delete value.answer_method;delete value.general_response;delete value.validation
  await assert.rejects(api.checkedAnswer(value,'직원 연차는?',[]))
})

test('small talk leaves the calculator route while numerical inputs keep it',()=>{
  for(const kind of ['leave','work']){
    for(const q of ['안녕','안녕하세요!','고마워요','파이썬 리스트 정렬 코드를 알려줘'])assert.equal(chatCalculationKind(q,{kind},true),null,q)
    for(const q of ['3135000원','총10시간','확인하고 계산'])assert.equal(chatCalculationKind(q,{kind},true),kind,q)
  }
})
