// Replay real public-source HTTP responses through the actual browser validator.
// No provider/network calls; unknown labels remain rejected.
import test from 'node:test'
import assert from 'node:assert/strict'
import {existsSync,readFileSync} from 'node:fs'
import {stripTypeScriptTypes} from 'node:module'
import {webcrypto} from 'node:crypto'

if (!globalThis.crypto) globalThis.crypto=webcrypto
const code=stripTypeScriptTypes(readFileSync(new URL('../../web/src/hr/api.ts',import.meta.url),'utf8'),{mode:'transform'})
const api=await import('data:text/javascript;base64,'+Buffer.from(code).toString('base64'))
const directory=new URL('../../../outputs/klink_hr_kepco_quality_20261116/after/single/',import.meta.url)
function recorded(id) {
  const path=new URL(id+'.json',directory)
  if (!existsSync(path)) return null
  return JSON.parse(readFileSync(path,'utf8')).turns[0]
}

for (const [id,intent] of [['KEPCO-HR-03-001','position_assignment'],['KEPCO-HR-08-001','education_assignment'],['P06','salary_structure']]) {
  test('recorded answer displays with checked intent: '+intent,t=>{
    const value=recorded(id)
    if (!value) return t.skip('Local recorded public-source response is unavailable')
    assert.ok(value.response.understanding.intents.includes(intent))
    return api.checkedAnswer(structuredClone(value.response),value.question,[]).then(answer=>{
      assert.ok(answer.paragraphs.length>0)
      assert.equal(answer.human_approved,false)
    })
  })
}

test('recorded standard contract retains its role and exact original body',async t=>{
  const value=recorded('P02')
  if (!value) return t.skip('Local recorded public-source response is unavailable')
  const answer=await api.checkedAnswer(structuredClone(value.response),value.question,[])
  assert.ok(answer.sources.some(source=>source.source_role==='contract_template'&&source.source_context.includes('별표 3-2')))
})

test('an unlisted semantic label is still rejected',async t=>{
  const value=recorded('P06')
  if (!value) return t.skip('Local recorded public-source response is unavailable')
  const answer=structuredClone(value.response)
  answer.understanding.intents=['unlisted_injected_intent']
  await assert.rejects(api.checkedAnswer(answer,value.question,[]))
})

test('source passage guidance renders only exact original quotes',async t=>{
  const value=recorded('P06')
  if (!value) return t.skip('Local recorded public-source response is unavailable')
  const answer=structuredClone(value.response)
  answer.status='needs_review'
  answer.paragraphs=[]
  answer.missing_information=['아래 근거 및 출처에 확인할 원문 구절을 표시했어요.']
  answer.answer_method='VERIFIED_SOURCE_PASSAGES'
  answer.validation='ORIGINAL_PASSAGES_RECONSTRUCTED'
  answer.provider_calls=[{phase:'question_understanding'},{phase:'source_selection'}]
  const checked=await api.checkedAnswer(answer,value.question,[])
  assert.equal(checked.paragraphs.length,0)
  assert.ok(checked.source_conditions.length)
  answer.source_conditions[0].quote='원문에 없는 조건을 임의로 추가합니다.'
  await assert.rejects(api.checkedAnswer(answer,value.question,[]))
})
