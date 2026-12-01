import test from 'node:test'
import assert from 'node:assert/strict'
import {applyQuestionToDataQuery,dataQueryForQuestion,formValue,setFormValue} from '../../web/src/calculations/calculationData.ts'

test('DB date scope follows the work question instead of calculating the whole month',()=>{
  const today='2026-11-14'
  for(const q of ['2026-11-13 근무수당 계산해줘','11월 13일 연장 야간수당 계산해줘','어제 수당 계산해줘']) {
    const query=dataQueryForQuestion('work',q,null,today)
    assert.equal(query.period,'2026-11');assert.deepEqual(query.work_dates,['2026-11-13'])
  }
  assert.equal(dataQueryForQuestion('work','지난달 수당',null,today).period,'2026-10')
  assert.equal(dataQueryForQuestion('work','10월 수당',null,today).period,'2026-10')
  assert.equal(dataQueryForQuestion('work','지난달 수당',null,'2026-01-01').period,'2025-12')
  assert.equal(dataQueryForQuestion('work','이번달 수당',null,today).work_dates,null)
  assert.throws(()=>dataQueryForQuestion('work','2026-10-31과 2026-11-01 수당',null,today))
})
test('hire dates do not silently select a different payroll month',()=>{
  const query=dataQueryForQuestion('leave','입사일2024-01-02 연차수당 계산해줘',null,'2026-11-14')
  assert.equal(query.period,'2026-11');assert.equal(query.include_cash,true)
  assert.equal(dataQueryForQuestion('leave','남은 연차 계산해줘',null,'2026-11-14').include_cash,false)
})
test('missing-value table edits the intended nested field without changing DB values',()=>{
  const values={kind:'work',monthly_ordinary_wage:'4180000',days:[{worked_on:'2026-11-13',night_minutes:null}]}
  setFormValue(values,'days.0.night_minutes',120)
  assert.equal(formValue(values,'days.0.night_minutes'),120)
  assert.equal(values.monthly_ordinary_wage,'4180000')
})

test('leave allowance can switch to balance without asking for an unnecessary wage',()=>{
  const cash=dataQueryForQuestion('leave','연차수당 계산해줘',null,'2026-11-15')
  assert.equal(cash.include_cash,true)
  for(const q of ['잔여 연차만 계산해줘','연차 계산해줘','연차수당 말고 남은 연차만 알려줘','남은 연차는 얼마나 되나요?']) {
    const balance=applyQuestionToDataQuery(cash,q)
    assert.equal(balance.include_cash,false,q)
    assert.equal(balance.scenario,cash.scenario)
    assert.equal(balance.period,cash.period)
    assert.equal(applyQuestionToDataQuery(balance,'확인하고 계산').include_cash,false)
    assert.equal(applyQuestionToDataQuery(balance,'연차수당으로 환산해줘').include_cash,true)
  }
  assert.equal(applyQuestionToDataQuery(cash,'2800000원').include_cash,true)
  assert.equal(applyQuestionToDataQuery(cash,'확인하고 계산').include_cash,true)
  assert.equal(applyQuestionToDataQuery(cash,'연차 계산해줘',true).include_cash,true)
  assert.equal(applyQuestionToDataQuery(cash,'연차 계산해줘').include_cash,false)
})
