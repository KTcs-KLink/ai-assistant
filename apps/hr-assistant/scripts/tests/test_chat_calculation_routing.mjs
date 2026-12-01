import test from 'node:test'
import assert from 'node:assert/strict'
import { chatCalculationKind } from '../../web/src/calculations/classifyCalculation.ts'
import { acceptedCalculationMessages } from '../../web/src/calculations/chatCalculation.ts'

test('compensation eligibility and amount lookups leave either calculator; explicit requests start it',()=>{
  for(const context of [null,{kind:'leave'},{kind:'work'}]) {
    for(const question of ['연차를 급여로 바꿀 수 있어?','남은 연차 돈으로 받을 수 있어?','연차수당 받을 수 있나요?','연차수당 얼마야?']) {
      assert.equal(chatCalculationKind(question,context),null,question)
    }
    for(const question of ['연차수당 계산해줘','남은 연차를 돈으로 환산해줘','연차수당 금액 구해줘']) {
      assert.equal(chatCalculationKind(question,context),'leave',question)
    }
  }
})

test('calculation followups keep their context and policy questions leave it',()=>{
  const context={kind:'work',messages:['근무수당 계산해줘']}
  for(const q of ['3135000원','총10시간','주 시작은 월요일','확인하고 계산','계산 종료']) assert.equal(chatCalculationKind(q,context),'work',q)
  for(const q of ['병가 때 진단서는 언제 제출하나요?','연차 계산기간은?','채용 규정 알려줘']) assert.equal(chatCalculationKind(q,context),null,q)
  assert.equal(chatCalculationKind('남은 연차 계산해줘',context),'leave')
  assert.equal(chatCalculationKind('어제 연장2시간 야간1시간',null),null)
  assert.equal(chatCalculationKind('어제 연장2시간 야간1시간',context),'work')
  assert.equal(chatCalculationKind('어제 휴일9시간 계산해줘',null),'work')
  assert.equal(chatCalculationKind('연장근무 12시간을 초과해도 되나요?',null),null)
  assert.equal(chatCalculationKind('연장근무 12시간을 초과해도 되나요?',context),null)
  assert.equal(chatCalculationKind('오늘 연장근무 3시간이면 가산율이 얼마예요?',null),null)
  assert.equal(chatCalculationKind('오늘 연장근무 3시간이면 가산율이 얼마예요?',context),null)
  assert.equal(chatCalculationKind('월급은 언제 들어와요?',context),null)
  assert.equal(chatCalculationKind('직원 자녀 학자금도 지원하나요?',context),null)
})

test('rejected calculation input is excluded from the next request history',()=>{
  const history=['야간수당 계산해줘','3135000원','어제','평일','8시간','-2시간']
  assert.deepEqual(acceptedCalculationMessages(history,{input_accepted:false}),history.slice(0,-1))
  assert.deepEqual(acceptedCalculationMessages(history,{}),history)
  assert.deepEqual(history.at(-1),'-2시간')
})

test('elliptical policy followups resume policy memory after calculations',()=>{
  for(const kind of ['work','leave']) {
    const context={kind}
    for(const q of ['그날이 휴일이면요?','그 날짜가 토요일이면요?','그때는요?','같은 사유면요?','그럼 증빙은?']) {
      assert.equal(chatCalculationKind(q,context,true),null,q)
    }
    assert.equal(chatCalculationKind('그날이 휴일이면요?',context,false),null)
  }
})

test('a calculator only retains recognized replies, edits and controls, never arbitrary new questions',()=>{
  for(const kind of ['work','leave']) {
    const context={kind}
    for(const q of ['네','응','평일','월요일','어제','2026-11-13','2023년 1월 2일','5일','4시간','야간 없음','사용한 연차 없음','출근율80% 이상','통상임금 맞아요','직접 입력으로 전환','DB 값 다시 불러줘']) {
      assert.equal(chatCalculationKind(q,context),kind,q)
      assert.equal(chatCalculationKind(q,null),null,q)
    }
    for(const q of ['오늘 날씨 어때?','인사팀 연락처 알려줘','내 급여내역 보여줘','연차 15일 계산하지 마','연장근무 2시간 기록 조회해줘','야간수당 계산 기준 알려줘','연차 계산해 주는 방법 알려줘','야간수당 산출해 주는 원리 설명해줘','안녕','욕해봐','연차 이월돼?','파이썬 코드 작성해줘'])
      assert.equal(chatCalculationKind(q,context),null,q)
  }
})

test('policy memory cannot steal calculation confirmation or arithmetic corrections',()=>{
  for(const kind of ['work','leave']) {
    const context={kind}
    for(const q of ['3135000원','2:00','총10시간','확인하고 계산','계산 종료','그날 2시간으로 수정','그날 휴일로 바꿔줘','다시 계산해줘','다시 산출해줘']) {
      assert.equal(chatCalculationKind(q,context,true),kind,q)
    }
  }
  assert.equal(chatCalculationKind('그날 야간2시간 계산해줘',{kind:'leave'},true),'work')
})

test('salary composition and reference questions leave an active calculator',()=>{
  for(const context of [null,{kind:'leave'},{kind:'work'}]) {
    for(const q of [
      '기준급에는 뭐가 들어가고 금액은 어디서 봐? 1년 계산 구간도 알려줘.',
      '기준급 구성은 어떻게 돼?',
      '기준급 금액은 어디서 확인하나요?',
      '기본연봉과 직무연봉 항목을 설명해줘',
      '급여 산정 구간은 언제부터 언제까지야?',
    ]) assert.equal(chatCalculationKind(q,context,true),null,q)
  }
})

test('salary values and explicit arithmetic retain calculator ownership',()=>{
  for(const kind of ['leave','work']) {
    const context={kind}
    for(const q of ['기준급 3135000원','기준급을 300만원으로 수정해줘','확인하고 계산'])
      assert.equal(chatCalculationKind(q,context,true),kind,q)
    assert.equal(chatCalculationKind('기준급 3135000원 연장2시간 야간1시간 계산해줘',context,true),'work')
  }
})
