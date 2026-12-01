import assert from 'node:assert/strict'
import test from 'node:test'
import { calculationKind } from '../../web/src/calculations/classifyCalculation.ts'

test('regulation questions keep the RAG route', () => {
  assert.equal(calculationKind('연차 계산기준은 어떻게 되나요?'), null)
  for (const question of [
    '연차를 급여로 바꿀 수 있어?',
    '남은 연차 돈으로 받을 수 있어?',
    '연차수당 받을 수 있나요?',
    '한전 직원의 연차휴가는 어느 날짜부터 어느 날짜까지를 한 해로 계산하나요?',
    '연차 계산기간과 연차 발생 기준은 어떻게 되나요?',
    '연차수당 계산 방법과 산식을 알려주세요.',
    '야간근무수당 계산 기준은 무엇인가요?',
    '퇴직금 계산기간은 언제부터인가요?',
  ]) assert.equal(calculationKind(question), null, question)
})

test('direct calculations retain the appropriate calculation classification', () => {
  for (const question of [
    '내 연차를 계산해줘',
    '입사일 기준으로 연차 계산해 주세요',
    '연차수당을 계산해줘',
    '남은 연차를 돈으로 환산해줘',
  ]) assert.equal(calculationKind(question), 'leave', question)
  for (const question of ['야간근무 수당 계산해줘', '연장근무 수당을 환산해 주세요']) {
    assert.equal(calculationKind(question), 'work', question)
  }
})

test('equivalent requests start calculations without requiring the literal word 계산', () => {
  for (const question of [
    '연차수당 산출해줘', '연차 산정 부탁해', '남은 연차 금액 구해줄래?',
    '연차수당 계산 좀 해주세요', '연차 계산해 볼래', '연차 계산 가능해?',
    '연차 계산기 열어줘', '연차 계산', '연차를 계산해 주실 수 있나요?',
    '연차수당 계산해서 알려줘', '연차수당 산출한 뒤 결과 알려줘',
    '연차 계산 한번만 해줘',
    '연차 15일 중 5일 썼는데 며칠 남아?', '연차 15일 받고 5일 쓰면 며칠 남아?',
  ]) assert.equal(calculationKind(question), 'leave', question)
  for (const question of [
    '야간수당 금액 구해줘', '연장수당 산출 부탁해', '근무수당 합산해줘',
    '휴일수당 계산 한 번 해줄래?', '연장수당 총액 뽑아주세요',
    '월급 300만원이고 연장 2시간이면 수당 얼마야?',
    '오늘 4시간 초과 근무했는데 얼마 더 받을 수 있어?',
    '오늘 4시간 연장 근무 했는데 수당이 어떻게 돼?',
    '오늘 네 시간 잔업했는데 수당은 얼마 정도 될까요?',
    '어제 오버타임 4시간 했는데 수당 금액 알려줘',
    '어제 2시간 연장근무했는데 수당 얼마나 나와?',
    '오늘 네 시간 더 일했는데 예상 수당은 얼마야?',
  ]) assert.equal(calculationKind(question), 'work', question)
})

test('stored amounts, balances, raw values and rule mentions alone never open a calculator', () => {
  for (const question of [
    '연차 몇개 남았어?', '남은 연차는 몇 일인가요?', '연차수당은 얼마인가요?',
    '연차수당 얼마야?', '야간수당 얼마야?', '어제 연장2시간 야간1시간',
    '연차 15일 받고 3일 사용했어', '연장근무 2시간 기록 조회해줘',
    '야간수당 계산 결과 보여줘', '연차 계산해 주는 방법 알려줘',
    '연차 계산 가능한 조건 알려줘', '연차 15일 계산하지 마',
    '연차 계산 말고 규정 알려줘', '연차 계산 필요 없어',
    '오늘 날씨 어때?', '정기 급여 지급일은 언제인가요?',
    '오늘 4시간 초과 근무했는데 수당 받을 수 있어?',
    '오늘 4시간 초과 근무한 수당 지급내역 조회해줘',
    '4시간 초과 근무했는데 얼마 더 받을 수 있어?',
  ]) assert.equal(calculationKind(question), null, question)
})
