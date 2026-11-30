import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {stripTypeScriptTypes} from 'node:module'
import {isLeaveBalanceLookup,chatCalculationKind} from '../../web/src/calculations/classifyCalculation.ts'
const moduleUrl=code=>'data:text/javascript;base64,'+Buffer.from(code).toString('base64')
const dataModule=moduleUrl(stripTypeScriptTypes(readFileSync(new URL('../../web/src/calculations/calculationData.ts',import.meta.url),'utf8'),{mode:'transform'}))
const lookupCode=stripTypeScriptTypes(readFileSync(new URL('../../web/src/calculations/leaveBalance.ts',import.meta.url),'utf8'),{mode:'transform'}).replace('./calculationData',dataModule)
const {checkedLeaveBalance,leaveBalanceQuery,leaveDays}=await import(moduleUrl(lookupCode))

test('remaining leave queries always select DB lookup, including after calculations',()=>{
  for(const question of ['연차 몇개 남았어?','내 연차 몇 개 남아?','잔여 연차 조회해줘','남은 연차 알려줘','연차 몇일 있어?',
    '올해 쉴 수 있는 날이 얼마나 남아 있는지 확인해줄래?','올해 휴가 며칠 남았어요?']){
    assert.equal(isLeaveBalanceLookup(question),true,question)
    for(const context of [null,{kind:'work'},{kind:'leave'}])assert.equal(chatCalculationKind(question,context,true),null,question)
  }
})
test('explicit arithmetic and policy questions do not become balance lookups',()=>{
  for(const question of ['연차 계산해줘','연차수당 얼마야?','연차 15일 받고 3일 사용했어','남은 연차 이월돼?','연차 발생 기준 알려줘',
    '병가로 쉴 수 있는 날이 얼마나 남았어?'])assert.equal(isLeaveBalanceLookup(question),false,question)
  assert.equal(chatCalculationKind('연차 계산해줘',null),'leave')
  assert.equal(chatCalculationKind('그럼 연차는 이월돼?',{kind:'work'},true),null)
})
test('current lookup resets an old calculation period and never requests cash data',()=>{
  const previous={kind:'work',scenario:'missing_night',period:'2026-09',include_cash:true}
  const query=leaveBalanceQuery('연차 얼마 남았어?',previous,'2026-11-17')
  assert.equal(query.period,'2026-11');assert.equal(query.scenario,'missing_night');assert.equal(query.include_cash,false);assert.equal(query.work_dates,null)
})
function reply(){return {kind:'leave_balance',status:'found',provider:'SUPABASE_SYNTHETIC',synthetic:true,llm_calls:0,employee_label:'시연 직원 A',as_of:'2026-11-17',dataset_version:'test',snapshot_id:'a'.repeat(64),text:'남은 연차는 10일입니다.',totals:{granted_minutes:7200,used_minutes:2400,remaining_minutes:4800,standard_day_minutes:480},excluded:{pending:1,future:0,expired:0},entries:[{entry_id:'GRANT',grant_batch_id:'BATCH',event_type:'grant',quantity_minutes:7200,effective_date:'2026-01-01',expires_at:'2026-12-31',source_revision:'1'},{entry_id:'USE',grant_batch_id:'BATCH',event_type:'use',quantity_minutes:2400,effective_date:'2026-11-01',expires_at:'2026-12-31',source_revision:'1'}]}}
test('DB totals must match source entries and zero is distinct from unknown',()=>{
  assert.equal(checkedLeaveBalance(reply()).status,'found');assert.equal(leaveDays(4800,480),'10');assert.equal(leaveDays(2640,480),'5.5');assert.equal(leaveDays(0,480),'0')
  for(const mutation of [r=>r.llm_calls=1,r=>r.synthetic=false,r=>r.totals.remaining_minutes=0,r=>r.totals.used_minutes=0,r=>r.entries.push(r.entries[0])]){
    const value=reply();mutation(value);assert.throws(()=>checkedLeaveBalance(value))
  }
  const value=reply();value.status='unavailable';value.totals=null;value.entries=[];assert.equal(checkedLeaveBalance(value).totals,null)
})
