import assert from 'node:assert/strict'
import test from 'node:test'
import { readFileSync } from 'node:fs'
import { stripTypeScriptTypes } from 'node:module'
import { createHash, webcrypto } from 'node:crypto'

if (!globalThis.crypto) globalThis.crypto = webcrypto
const text = readFileSync(new URL('../../web/src/hr/api.ts', import.meta.url), 'utf8')
const api = await import('data:text/javascript;base64,' + Buffer.from(stripTypeScriptTypes(text, {mode:'transform'})+'\n//# sourceURL=klink-hr-api-contract.js').toString('base64'))
const sha = text => createHash('sha256').update(text).digest('hex')
const sourcePath = '/api/calculators/rule-sources/cash_conditions'
const source = {id:'cash_conditions', title:'가상 검사 규정', section:'제14조 검사 조건', text:'가상 검사에만 쓰는 연차수당 조건 원문입니다.',
  origin_type:'CALCULATION_ONLY_LAYOUT_REVIEW', source_url:sourcePath, original_url:sourcePath+'/original',
  origin_chunk_ids:['HF-abcdef123456'], source_file_sha256:'b'.repeat(64), native_layout:{page:3}, human_approved:false,ktcs_applicable:false}
source.text_sha256=sha(source.text)
const basis = {version:'test-only-calculation-v1',revision:'a'.repeat(64),source_mode:'VERIFIED_CHUNKS',status:'VERIFIED',
  application_note:'계산 근거의 조건 안내이며 개인 지급 확정이 아닙니다.',parameters:[],sources:[source]}
const answer = {company:'KEPCO',ktcs_applicable:false,human_approved:false,employee_data_sent:false,status:'answered',
  answer_method:'VERIFIED_CALCULATION_RULE_REFERENCE',validation:'CALCULATION_RULE_SOURCE_CHECKED_NOT_HUMAN_APPROVAL',
  calculation_reference:{scope:'CALCULATION_RULE_REFERENCE_ONLY',general_rag_eligibility_changed:false,basis},
  paragraphs:[{text:'가상 검사용 조건 안내입니다.',citations:[]}],sources:[],missing_information:[],source_conditions:[],condition_review_required:[],
  notice:'한전 참고자료',provider_calls:[{phase:'question_understanding'}],
  understanding:{status:'ready',intents:['annual_leave_compensation'],interpreted_as:'연차수당 보상 조건',employment:'unspecified',
    explicit_conditions:[],clarification:'',original_question_preserved:true,employee_profile_sent:false,eligibility_decision:false}}
const clone = value => structuredClone(value)
let requests=[]
function mockedFetch(catalog=basis,current=source) {
  requests=[]
  globalThis.fetch = async path => {
    requests.push(path)
    assert.ok(['/api/calculators/leave/rules',sourcePath].includes(path),'Only fixed local source routes may be called')
    return Response.json(path==='/api/calculators/leave/rules'?catalog:current)
  }
}

test('calculation condition reference verifies revision and exact current source',async()=>{
  mockedFetch()
  assert.equal((await api.checkedAnswer(clone(answer),'연차를 급여로 바꿀 수 있어?',[])).answer_method,answer.answer_method)
  assert.deepEqual(requests,['/api/calculators/leave/rules',sourcePath])
})

test('malformed or mixed evidence is rejected before any verification request',async()=>{
  const mutations=[
    a=>delete a.calculation_reference,
    a=>a.calculation_reference.general_rag_eligibility_changed=true,
    a=>a.calculation_reference.scope='GENERAL_RAG',
    a=>a.calculation_reference.basis.sources[0].source_url='https://example.invalid/source',
    a=>a.calculation_reference.basis.sources[0].original_url='https://example.invalid/original',
    a=>a.calculation_reference.basis.sources[0].text+='변조',
    a=>a.calculation_reference.basis.sources[0].human_approved=true,
    a=>a.calculation_reference.basis.sources[0].ktcs_applicable=true,
    a=>a.calculation_reference.basis.sources[0].origin_type='ACTIVE_HR_CHUNK',
    a=>a.sources.push(clone(source)),
    a=>a.paragraphs[0].citations.push({source_id:'cash_conditions',quote:source.text}),
    a=>a.provider_calls.push({phase:'draft'}),
    a=>a.understanding.intents=['annual_leave_entitlement'],
    a=>a.status='needs_review',
    a=>a.answer_method='SOURCE_EXTRACTED_FACTS',
    a=>a.human_approved=true,
  ]
  for(const mutate of mutations){
    mockedFetch();const changed=clone(answer);mutate(changed)
    await assert.rejects(api.checkedAnswer(changed,'연차를 급여로 바꿀 수 있어?',[]))
    assert.equal(requests.length,0,mutate.toString())
  }
})

test('changed revision, registered source, or refetched body cannot be displayed',async()=>{
  mockedFetch({...clone(basis),revision:'c'.repeat(64)})
  await assert.rejects(api.checkedAnswer(clone(answer)))
  assert.deepEqual(requests,['/api/calculators/leave/rules'])
  const changed=clone(source);changed.text+='변경';changed.text_sha256=sha(changed.text)
  mockedFetch(basis,changed)
  await assert.rejects(api.checkedAnswer(clone(answer)))
  mockedFetch({...clone(basis),sources:[{...source,title:'다른 규정'}]})
  await assert.rejects(api.checkedAnswer(clone(answer)))
})

test('normal RAG has no calculator requests and cannot accept calculation-only sources',async()=>{
  mockedFetch()
  const normal={company:'KEPCO',ktcs_applicable:false,human_approved:false,employee_data_sent:false,status:'needs_review',
    paragraphs:[],sources:[],missing_information:['추가 확인 필요'],notice:'한전 참고자료',provider_calls:[]}
  await api.checkedAnswer(normal)
  assert.equal(requests.length,0)
  await assert.rejects(api.checkedAnswer({...normal,sources:[{...source,answer_eligible:true,review_only:false}]}))
  assert.equal(requests.length,0)
})

const workCatalogPath = '/api/calculators/work-allowance/rules'
const workSources = [
  ['night_window', '시행세칙', '제13조 야간근무수당', '지급 시간 22시부터 다음 날 6시까지', 3],
  ['allowance_table', '연봉 및 복리후생관리규정', '별표4 법정수당 지급액', '야간근무수당 단가 통상임금 × 0.5/209', 8],
].map(([id,title,section,text,page]) => {
  const source_url = '/api/calculators/rule-sources/'+id
  return {...source,id,title,section,text,text_sha256:sha(text),source_url,original_url:source_url+'/original',native_layout:{page}}
})
const workBasis = {...basis,sources:workSources}
const workAnswer = {...answer,understanding:undefined,provider_calls:[],
  calculation_reference:{...answer.calculation_reference,topic:'night_allowance',basis:workBasis}}

function mockWorkFetch(current=workSources) {
  requests=[]
  const allowed=new Map([[workCatalogPath,workBasis],...current.map(item=>[item.source_url,item])])
  globalThis.fetch=async path=>{
    requests.push(path)
    assert.ok(allowed.has(path),'Only the scoped calculator routes may be called')
    return Response.json(allowed.get(path))
  }
}

test('night allowance reference checks both originals against the work catalog',async()=>{
  mockWorkFetch()
  const checked=await api.checkedAnswer(clone(workAnswer),'야간수당 지급 기준을 알려줘')
  assert.equal(checked.calculation_reference.topic,'night_allowance')
  assert.deepEqual(requests,[workCatalogPath,...workSources.map(item=>item.source_url)])
})

test('an absent, substituted or changed night allowance source is rejected',async()=>{
  for(const mutate of [
    reply=>reply.calculation_reference.basis.sources.pop(),
    reply=>reply.calculation_reference.basis.sources[1]=clone(source),
    reply=>reply.calculation_reference.basis.sources[0].original_url='https://example.invalid/',
    reply=>reply.provider_calls.push({phase:'draft'}),
  ]){
    mockWorkFetch()
    const changed=clone(workAnswer)
    mutate(changed)
    await assert.rejects(api.checkedAnswer(changed))
    assert.deepEqual(requests,[])
  }
  mockWorkFetch([workSources[0],{...workSources[1],source_file_sha256:'c'.repeat(64)}])
  await assert.rejects(api.checkedAnswer(clone(workAnswer)))
})
