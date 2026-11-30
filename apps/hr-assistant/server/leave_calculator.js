'use strict'
const el = (id) => document.getElementById(id)
const make = (tag, text, cls) => {
  const item = document.createElement(tag)
  if (text !== undefined) item.textContent = text
  if (cls) item.className = cls
  return item
}
let sequence = 0
let pending = null
const today = () => new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Seoul' }).format(new Date())
function invalidate() {
  sequence += 1
  pending?.abort()
  el('result').hidden = true
  el('result').replaceChildren()
  el('error').textContent = ''
}
function changeMode() {
  const manual = el('mode').value === 'manual'
  el('tenure-fields').hidden = manual
  el('manual-fields').hidden = !manual
  for (const input of el('tenure-fields').querySelectorAll('input,select')) input.disabled = manual
  for (const input of el('manual-fields').querySelectorAll('input,select')) input.disabled = !manual
  el('hire-date').required = !manual
  for (const id of ['granted-days', 'period-start', 'period-end']) el(id).required = manual
}
function addUsage() {
  if (el('usage-rows').children.length >= 120) return
  invalidate()
  const row = make('div', undefined, 'usage-row')
  const dateLabel = make('label', '사용 날짜')
  const date = document.createElement('input')
  date.type = 'date'; date.required = true; date.dataset.field = 'date'; date.min = '1960-01-01'; date.max = el('as-of').value || '2100-12-31'
  dateLabel.append(date)
  const hourLabel = make('label', '사용시간 (시간)')
  const hours = document.createElement('input')
  hours.type = 'number'; hours.min = '0.5'; hours.max = '8'; hours.step = '0.5'; hours.required = true; hours.dataset.field = 'hours'; hours.placeholder = '예: 8'
  hourLabel.append(hours)
  const remove = make('button', '내역 삭제', 'secondary')
  remove.type = 'button'; remove.addEventListener('click', () => { invalidate(); row.remove(); el('add-usage').focus() })
  row.append(dateLabel, hourLabel, remove); el('usage-rows').append(row); date.focus()
}
function payload() {
  const manual = el('mode').value === 'manual'
  const data = {
    mode: el('mode').value, as_of: el('as-of').value, standard_work: el('standard-work').checked,
    used_leave: [...el('usage-rows').children].map(row => ({ used_on: row.querySelector('[data-field="date"]').value, hours: row.querySelector('[data-field="hours"]').value })),
    compensation: el('compensation').value,
  }
  if (manual) Object.assign(data, { granted_days: el('granted-days').value, period_start: el('period-start').value, period_end: el('period-end').value })
  else Object.assign(data, { hire_date: el('hire-date').value, attendance: el('attendance').value,
    active_on_reference_date: el('active').checked, special_periods: el('special-periods').checked,
    full_attendance_months: el('full-months').value === '' ? null : Number(el('full-months').value) })
  if (el('wage').value || el('wage-month').value) Object.assign(data, {
    monthly_ordinary_wage: el('wage').value || null, wage_reference_month: el('wage-month').value || null,
    ordinary_wage_confirmed: el('wage-confirmed').checked,
  })
  return data
}
function showResult(data) {
  const target = el('result')
  target.replaceChildren(); target.hidden = false
  if (data.status === 'REVIEW_REQUIRED') {
    target.append(make('h2', '추가 확인이 필요해요'), make('p', data.message))
    return
  }
  target.append(make('h2', '입력값 기준 참고 계산'), make('p', `${data.period_start} ~ ${data.period_end} 부여분 · 기준일 ${data.as_of}`, 'hint'))
  const metrics = make('div', undefined, 'metrics')
  for (const [label, value] of [['부여일수', `${data.granted_days}일`], ['사용시간', `${data.used_hours}시간`], [data.use_period_expired ? '기간 종료 후 미사용분' : '잔여연차', `${data.remaining_days}일`]]) {
    const metric = make('div', undefined, 'metric'); metric.append(make('span', label), make('strong', value)); metrics.append(metric)
  }
  target.append(metrics, make('p', data.grant_formula, 'formula'), make('p', data.balance_formula, 'formula'))
  if (data.conversion_amount_krw !== null) {
    const money = new Intl.NumberFormat('ko-KR').format(data.conversion_amount_krw)
    target.append(make('p', `잔여시간의 세전 환산액 ${money}원`, 'money'), make('p', `임금 산정 기준월 ${data.wage_reference_month}`, 'hint'), make('p', data.allowance_formula, 'formula'))
    target.append(make('p', data.compensation_estimate_krw === null ? '보상 여부 미확인 · 지급 예상액을 확정하지 않았어요.' : `선택한 보상 가정의 세전 예상액: ${new Intl.NumberFormat('ko-KR').format(data.compensation_estimate_krw)}원`, 'notice'))
  }
  const notes = make('ul'); for (const text of data.warnings) notes.append(make('li', text))
  target.append(notes, make('p', `KEPCO 참고 규정 · ${data.rules.version} · KTCS 적용 미확인`, 'hint'))
}
el('add-usage').addEventListener('click', addUsage)
el('mode').addEventListener('change', changeMode)
el('as-of').addEventListener('change', () => {
  for (const input of el('usage-rows').querySelectorAll('[data-field="date"]')) input.max = el('as-of').value
})
el('calculator-form').addEventListener('input', invalidate)
el('calculator-form').addEventListener('change', invalidate)
el('calculator-form').addEventListener('reset', () => {
  invalidate(); el('usage-rows').replaceChildren()
  // The reset event precedes the browser's default reset action. Update visibility afterwards.
  setTimeout(() => { el('as-of').value = today(); changeMode() }, 0)
})
el('calculator-form').addEventListener('submit', async (event) => {
  event.preventDefault(); invalidate()
  const current = sequence
  const controller = new AbortController(); pending = controller
  el('calculate').disabled = true
  el('calculate').textContent = '계산하고 있어요…'
  try {
    const response = await fetch('/api/calculators/leave', { method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'omit', cache: 'no-store', body: JSON.stringify(payload()), signal: controller.signal })
    const data = await response.json()
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '입력 항목과 값의 범위를 확인해 주세요.')
    if (sequence === current) showResult(data)
  } catch (error) {
    if (error.name !== 'AbortError' && sequence === current) el('error').textContent = error instanceof TypeError ? '계산 서버에 연결하지 못했어요. 잠시 후 다시 시도해 주세요.' : error.message
  } finally {
    if (pending === controller) { pending = null; el('calculate').disabled = false; el('calculate').textContent = '연차·수당 계산하기' }
  }
})
el('as-of').value = today(); changeMode()
fetch('/api/calculators/leave/rules', { credentials: 'omit', cache: 'no-store' }).then(async response => {
  if (!response.ok) throw new Error('rules unavailable')
  const data = await response.json(); const target = el('source-content'); target.replaceChildren(make('p', data.notice))
  for (const formula of Object.values(data.formulae)) target.append(make('p', formula, 'formula'))
  for (const source of data.sources) {
    const entry = make('div', undefined, 'source-entry')
    entry.append(make('strong', `${source.title} · ${source.section}`), make('p', source.summary), make('p', '설명용 요약 · 직접 인용문 아님', 'hint'), make('code', `원본 SHA-256: ${source.source_file_sha256}`)); target.append(entry)
  }
}).catch(() => { el('source-content').textContent = '규정 정보를 불러오지 못했어요. 서버 연결을 확인해 주세요.' })
