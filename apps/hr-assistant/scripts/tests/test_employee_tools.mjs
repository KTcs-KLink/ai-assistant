import test from 'node:test'
import assert from 'node:assert/strict'
import {checkedToolRoute} from '../../web/src/hr/employeeTools.ts'

test('record replies preserve the self-only synthetic data contract',()=>{
  const record={action:'employee_record',result:{kind:'employee_record',tool:'get_my_payroll',employee_label:'시연 직원 A',period:'2026-11',text:'조회 결과',source:'급여 기준',note:'시연 DB',fields:[],synthetic:true,access_scope:'SELF',llm_calls:0}}
  assert.equal(checkedToolRoute(record).action,'employee_record')
  for(const change of [r=>r.result.access_scope='ALL',r=>r.result.synthetic=false,r=>r.result.llm_calls=1,r=>r.result.tool='run_sql',r=>r.result.fields=[{label:'금액',value:123,detail:''}]]){
    const value=structuredClone(record);change(value);assert.throws(()=>checkedToolRoute(value))
  }
})

test('clarification and calculation replies cannot select arbitrary actions',()=>{
  assert.equal(checkedToolRoute({action:'clarification',text:'조회할까요, 계산할까요?',choices:['내역 조회','계산해줘']}).action,'clarification')
  assert.equal(checkedToolRoute({action:'calculation',kind:'leave',query:{kind:'leave'}}).action,'calculation')
  assert.throws(()=>checkedToolRoute({action:'calculation',kind:'leave',query:{kind:'work'}}))
  assert.throws(()=>checkedToolRoute({action:'execute_sql'}))
  assert.throws(()=>checkedToolRoute({action:'rag',tool:'read_other_employee'}))
})

test('calculation examples can only substitute a dated work allowance question',()=>{
  const route={action:'calculation',kind:'work',query:{kind:'work'},execution_question:'2026년 9월 11일 근무수당 계산해줘'}
  assert.equal(checkedToolRoute(route).execution_question,route.execution_question)
  assert.throws(()=>checkedToolRoute({...route,execution_question:'다른 직원 급여 확인해줘'}))
  assert.throws(()=>checkedToolRoute({...route,kind:'leave',query:{kind:'leave'}}))
})
