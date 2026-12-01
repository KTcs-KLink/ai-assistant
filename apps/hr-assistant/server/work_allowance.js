'use strict'
const el = id => document.getElementById(id)
const make = (tag, text, cls) => { const node = document.createElement(tag); if(text!==undefined) node.textContent=text; if(cls) node.className=cls; return node }
const today = () => new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Seoul'}).format(new Date())
const money = value => new Intl.NumberFormat('ko-KR').format(value)
const duration = minutes => `${Math.floor(minutes/60)}시간${minutes%60 ? ` ${minutes%60}분` : ''}`
let sequence=0, rowSequence=0, pending=null
function invalidate() { sequence++; pending?.abort(); el('result').hidden=true; el('result').replaceChildren(); el('error').textContent='' }
function setPeriod() {
  const date=today(); const [year,month]=date.split('-').map(Number)
  el('as-of').value=date; el('period-start').value=date.slice(0,7)+'-01'
  el('period-end').value=date.slice(0,7)+'-'+new Date(Date.UTC(year,month,0)).getUTCDate()
}
function timeFields(title, field, row, index) {
  const group=make('fieldset'); group.append(make('legend',title)); const pair=make('div',undefined,'time-pair')
  for(const unit of ['hours','minutes']) {
    const label=make('label');const input=document.createElement('input'); input.type='number';input.min='0';input.max=unit==='hours' ? (field==='night'?'8':'24') : '59';input.step='1';input.required=true
    input.dataset.field=field+'-'+unit;input.setAttribute('aria-label',`${index}번 ${title} ${unit==='hours'?'시간':'분'}`)
    input.value=field==='actual' && unit==='hours' ? '' : '0'; label.append(input,make('span',unit==='hours'?'시간':'분'));pair.append(label)
  }
  group.append(pair);row.append(group)
}
function addWork() {
  if(el('work-rows').children.length>=62) return
  invalidate(); const index=++rowSequence
  const row=make('fieldset',undefined,'work-row');row.append(make('legend',`근무 내역 ${index}`))
  const grid=make('div',undefined,'grid'), dateLabel=make('label','정산 근무일'), date=document.createElement('input')
  date.type='date';date.required=true;date.min=el('period-start').value;date.max=el('as-of').value;date.dataset.field='date';date.setAttribute('aria-label',`${index}번 정산 근무일`);dateLabel.append(date)
  const typeLabel=make('label','근무일 구분'),type=document.createElement('select');type.dataset.field='type';type.setAttribute('aria-label',`${index}번 근무일 구분`)
  for(const [value,text] of [['unknown','미확인·무급휴무 등 별도 확인'],['workday','소정근로일 (정상 근로분 월급에 포함)'],['holiday','확인된 휴일 (실근무시간 자동 분할)']]) {const option=make('option',text);option.value=value;type.append(option)}
  typeLabel.append(type);grid.append(dateLabel,typeLabel);row.append(grid)
  const times=make('div',undefined,'time-grid');timeFields('실근무시간','actual',times,index);timeFields('인정 연장시간','overtime',times,index);timeFields('야간시간 (22~06시)','night',times,index);row.append(times)
  type.addEventListener('change',()=>{for(const input of times.querySelectorAll('[data-field^="overtime-"]')){input.disabled=type.value==='holiday';if(input.disabled)input.value='0'}})
  const remove=make('button','내역 삭제','secondary');remove.type='button';remove.addEventListener('click',()=>{invalidate();row.remove();el('add-work').focus()});row.append(remove);el('work-rows').append(row)
}
function minutes(row,field) { return Number(row.querySelector(`[data-field="${field}-hours"]`).value)*60+Number(row.querySelector(`[data-field="${field}-minutes"]`).value) }
function payload() {
  return {as_of:el('as-of').value,period_start:el('period-start').value,period_end:el('period-end').value,
    monthly_ordinary_wage:el('wage').value,wage_reference_month:el('wage-month').value,
    week_start_weekday:el('week-start').value===''?null:Number(el('week-start').value),
    standard_cash_scope_confirmed:el('scope-confirmed').checked,ordinary_wage_confirmed:el('wage-confirmed').checked,
    classification_confirmed:el('classification-confirmed').checked,special_conditions:el('special').checked,
    days:[...el('work-rows').children].map(row=>({worked_on:row.querySelector('[data-field="date"]').value,day_type:row.querySelector('[data-field="type"]').value,
      actual_minutes:minutes(row,'actual'),overtime_minutes:minutes(row,'overtime'),night_minutes:minutes(row,'night')}))}
}
const labels={overtime:'연장근무 (1.5배)',holiday_within_8:'휴일 8시간 이내 (1.5배)',holiday_over_8:'휴일 8시간 초과 (2배)',night:'야간 가산 (0.5배)'}
function showResult(data) {
  const result=el('result');result.replaceChildren();result.hidden=false
  if(data.status==='REVIEW_REQUIRED'){result.append(make('h2','추가 확인이 필요해요'),make('p',data.message));return}
  result.append(make('h2','입력한 근무시간의 세전 추가수당'),make('p',`${data.period_start} ~ ${data.period_end} · 임금 기준월 ${data.wage_reference_month}`,'result-subtitle'))
  result.append(make('p',`총합을 마지막에 반올림한 참고액 ${money(data.reference_total_krw)}원`,'money'))
  const rounding=make('div',undefined,data.rounding_review_required?'rounding':'hint')
  rounding.append(make('strong',data.rounding_review_required?'반올림 순서 확인이 필요해요':'두 반올림 가정의 결과가 같아요'),make('p',`수당 항목별 반올림 가정: ${money(data.per_allowance_rounding_total_krw)}원 · 총합 반올림 가정: ${money(data.reference_total_krw)}원`));result.append(rounding)
  const metrics=make('div',undefined,'metrics')
  for(const [title,time] of [['인정 연장',data.components.overtime.minutes],['휴일 실근무',data.components.holiday_within_8.minutes+data.components.holiday_over_8.minutes],['겹쳐 가산하는 야간',data.components.night.minutes]]) {const metric=make('div',undefined,'metric');metric.append(make('span',title),make('strong',duration(time)));metrics.append(metric)}
  result.append(metrics)
  const scroll=make('div',undefined,'table-scroll'),table=make('table');table.append(make('caption','구간별 산식 · 항목 금액은 반올림 전 소수 6자리 표시'))
  const head=make('tr');for(const title of ['수당 구간','인정시간','산식','반올림 전 금액 (원)'])head.append(make('th',title));table.append(head)
  for(const [key,component] of Object.entries(data.components)){const row=make('tr');for(const value of [labels[key],duration(component.minutes),`월 통상임금 ÷ 209 × ${component.rate} × ${component.minutes}/60`,component.amount.display_krw])row.append(make('td',value));table.append(row)}scroll.append(table);result.append(scroll)
  const details=make('details');details.append(make('summary','근무일별 8시간 구분 확인'));for(const day of data.details)details.append(make('p',`${day.worked_on} · ${day.day_type==='holiday'?'휴일':'통상 근무일'} · 실근무 ${duration(day.actual_minutes)} · 연장 ${duration(day.overtime)} · 휴일 8시간 이내 ${duration(day.holiday_within_8)} / 초과 ${duration(day.holiday_over_8)} · 야간 ${duration(day.night)}`));result.append(details)
  const notes=make('ul');for(const text of data.warnings)notes.append(make('li',text));result.append(notes,make('p',data.rules.version,'hint'))
}
el('add-work').addEventListener('click',addWork)
for(const id of ['as-of','period-start'])el(id).addEventListener('change',()=>{for(const row of el('work-rows').children){row.querySelector('[data-field="date"]').min=el('period-start').value;row.querySelector('[data-field="date"]').max=el('as-of').value}})
el('work-form').addEventListener('input',invalidate);el('work-form').addEventListener('change',invalidate)
el('work-form').addEventListener('reset',()=>{invalidate();el('work-rows').replaceChildren();rowSequence=0;setTimeout(()=>{setPeriod();addWork()},0)})
el('work-form').addEventListener('submit',async event=>{
  event.preventDefault();invalidate();const current=sequence,controller=new AbortController();pending=controller;el('calculate').disabled=true;el('calculate').textContent='계산하고 있어요…'
  try {const response=await fetch('/api/calculators/work-allowance',{method:'POST',headers:{'Content-Type':'application/json'},credentials:'same-origin',cache:'no-store',body:JSON.stringify(payload()),signal:controller.signal});const data=await response.json();if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:'입력값을 확인해 주세요.');if(sequence===current)showResult(data)}
  catch(error){if(error.name!=='AbortError'&&sequence===current)el('error').textContent=error instanceof TypeError?'계산 서버에 연결하지 못했어요. 다시 시도해 주세요.':error.message}
  finally{if(pending===controller){pending=null;el('calculate').disabled=false;el('calculate').textContent='근무수당 계산하기'}}
})
setPeriod();addWork()
fetch('/api/calculators/work-allowance/rules',{credentials:'same-origin',cache:'no-store'}).then(async response=>{
  if(!response.ok)throw new Error('rules unavailable');const data=await response.json(),target=el('source-content');target.replaceChildren(make('p',data.notice))
  el('rule-origin').textContent=data.source_mode==='PUBLIC_STATUTE_DEMO'?'근로기준법 공개 조문에 따른 팀 시연 참고 계산':'수집한 한전 공개 규정의 산식에 따른 참고 계산'
  for(const formula of Object.values(data.formulae))target.append(make('p',formula,'formula'))
  for(const source of data.sources){const block=make('div',undefined,'source-entry');block.append(make('strong',source.title+' · '+source.section),make('p',source.summary),make('p','설명용 요약 · 직접 인용문 아님','hint'));if(source.source_file_sha256)block.append(make('code','원본 SHA-256: '+source.source_file_sha256));target.append(block)}
  for(const source of data.supplementary_sources){const link=make('a',source.title);link.href=source.url;link.target='_blank';link.rel='noreferrer';const paragraph=make('p');paragraph.append(link);target.append(paragraph)}
}).catch(()=>{el('source-content').textContent='규정 정보를 불러오지 못했어요. 서버 연결을 확인해 주세요.'})
