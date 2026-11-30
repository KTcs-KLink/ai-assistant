import test from 'node:test'
import assert from 'node:assert/strict'
import {minutesFromInput,timeForInput,usedHours} from '../../web/src/calculations/calculationForm.ts'

test('time inputs preserve minutes and distinguish missing values from zero',()=>{
  for (const minutes of [0,1,30,120,1439,1440]) assert.equal(minutesFromInput(timeForInput(minutes),'시간'),minutes)
  assert.equal(minutesFromInput('2.5','야간'),150)
  assert.equal(minutesFromInput('','야간'),null)
  assert.equal(timeForInput(null),'')
})
test('invalid and sub-minute time inputs are rejected without rounding',()=>{
  for(const input of ['-2','2:60','2.333','NaN','1e2','24:01']) assert.throws(()=>minutesFromInput(input,'시간'),input)
  assert.throws(()=>minutesFromInput('8:01','야간',480))
})
test('leave day and hour quantities convert exactly in decimal arithmetic',()=>{
  assert.equal(usedHours('5','days'),'40')
  assert.equal(usedHours('0.0625','days'),'0.5')
  assert.equal(usedHours('1.0625','days'),'8.5')
  assert.equal(usedHours('0.5','hours'),'0.5')
  assert.equal(usedHours('0','days'),'0')
  assert.equal(usedHours('','days'),null)
  for(const input of ['-1','1e2','1.00001']) assert.throws(()=>usedHours(input,'days'))
})
