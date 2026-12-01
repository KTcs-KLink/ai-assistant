import { useState } from 'react'
import type { CalculationReply } from '../calculations/chatCalculation'
import type { CalculationFormValues } from '../calculations/calculationForm'
import { CalculationInputTable } from './CalculationInputTable'
import { CalculationRuleBasis } from './CalculationRuleBasis'
import { CalculationDbInputs } from './CalculationDbInputs'
import './calculation-message.css'

const LABELS: Record<string,string> = {overtime:'연장수당',holiday_within_8:'휴일 8시간 이내',holiday_over_8:'휴일 8시간 초과',night:'야간 가산'}
const won = (value: number) => value.toLocaleString('ko-KR')+'원'

export function CalculationMessage({reply, send, submit, active, disabled}: {reply:CalculationReply;send:(text:string)=>void;submit:(values:CalculationFormValues)=>void;active:boolean;disabled:boolean}) {
  const [editing,setEditing] = useState(false)
  const showTable=!!reply.form_values && active && (reply.status==='collecting' || reply.status==='confirmation' || reply.status==='review_required' || editing)
  const editable=reply.status==='collecting' || reply.status==='review_required' || editing
  const result=editing ? undefined : reply.result
  const source=reply.data_source
  const workResult=reply.kind==='work' ? result : undefined
  const preview=workResult || editing ? undefined : reply.overtime_preview
  const choices=reply.form_values && (reply.status==='collecting' || editing) ? ['계산 종료'] : reply.choices
  const prompt=editing?'입력표를 수정한 뒤 다시 확인해 주세요.'
    :reply.status==='collecting' && reply.form_values && reply.input_accepted!==false
      ?'계산에 필요한 값만 입력해 주세요.'
      :reply.text
  return <section className="chat-calculation" aria-label="채팅 계산 안내">
    {!result && <span className="chat-calculation-tag">{reply.kind==='work'?'근무수당':'연차·연차수당'}</span>}
    {preview && <>
      <strong className="chat-calculation-total">연장수당 참고액 {won(preview.reference_krw)}</strong>
      <p>통상근무일에 연장근무 {preview.minutes}분이 인정된다는 가정이에요. 야간·휴일 가산을 포함한 금액은 아래 조건을 확인한 뒤 계산합니다.</p>
    </>}
    {workResult && <>
      <strong className="chat-calculation-total">추가 수당 참고 합계 {won(workResult.reference_total_krw ?? 0)}</strong>
      <dl className="chat-calculation-amounts">{Object.entries(workResult.components??{}).filter(([,part])=>part.minutes>0).map(([key,part])=><div key={key}><dt>{LABELS[key]??key} · {part.minutes}분</dt><dd>{Number(part.amount.display_krw).toLocaleString('ko-KR',{maximumFractionDigits:2})}원</dd></div>)}</dl>
      {workResult.rounding_review_required && <p>항목별 반올림 가정: {won(workResult.per_allowance_rounding_total_krw??0)}. 실제 정산의 반올림 순서는 추가 확인이 필요합니다.</p>}
    </>}
    {!result && <p className={reply.input_accepted===false?'chat-table-error':undefined} role={reply.input_accepted===false?'alert':undefined}>{prompt}</p>}
    {!reply.form_values && (reply.question ? <p><strong>{reply.question}</strong></p> : reply.missing.length>0 && <ul>{reply.missing.map(item=><li key={item}>{item}</li>)}</ul>)}
    {showTable && reply.form_values && <>
      {reply.status==='review_required' && <p className="chat-table-hint">입력값을 수정할 수 있습니다. 별도 운영 기준이 필요한 경우에는 담당자 확인이 필요합니다.</p>}
      {reply.status==='collecting' && !source && <p className="chat-table-hint">확인할 항목: {reply.missing.join(' · ')}</p>}
      {source && reply.status==='collecting' && source.missing_fields.length===0 && reply.missing.length>0 && <p className="chat-table-error" role="alert">{reply.missing[0]}</p>}
      {source ? editable && <CalculationDbInputs source={source} values={reply.form_values} submit={submit} disabled={disabled} editing={editing || reply.status==='review_required' || source.missing_fields.length===0}/> : <CalculationInputTable values={reply.form_values} submit={submit} disabled={disabled} readOnly={!editable}/>}
    </>}
    {reply.status==='confirmation' && !editing && <ul className="chat-calculation-summary">{reply.summary.filter(item=>!reply.form_values || item.startsWith('확인할 계산 가정:')).map(item=><li key={item}>{item}</li>)}</ul>}
    {result && reply.kind==='leave' && <>
      <strong className="chat-calculation-total">입력한 부여분의 잔여 연차 {result.remaining_days}일 · {result.remaining_hours}시간</strong>
      {result.conversion_amount_krw!=null && <p>연차수당 환산 참고액 <strong>{won(result.conversion_amount_krw)}</strong></p>}
    </>}
    {!result && active && reply.form_values && !editable && (!source || source.editable_fields.length>0) && <button className="chat-table-edit" type="button" disabled={disabled} onClick={()=>setEditing(true)}>{source?'직접 입력값 수정':'입력표 수정'}</button>}
    {!result && choices.length>0 && <div className="chat-calculation-choices">{choices.map(choice=><button type="button" className={choice==='확인하고 계산'?'chat-table-submit':undefined} disabled={disabled} key={choice} onClick={()=>send(choice)}>{choice}</button>)}</div>}
    {reply.rule_basis&&<CalculationRuleBasis basis={reply.rule_basis} title="근거 및 출처" compact additionalSources={result?.rules.sources}>
      {source && <p><strong>본인 기록</strong> · {reply.kind==='work'?'시연 급여·근태':'시연 연차 원장'} · {source.query.period}
        {reply.kind==='work' && !source.query.work_dates?.length && ` · ${source.through}까지 마감`}
      </p>}
      {result&&<details className="chat-calculation-breakdown"><summary>계산식 보기</summary>
        {!source && <>
          <ul>{reply.summary.map(item=><li key={item}>{item}</li>)}</ul>
          {reply.kind==='leave' && [result.grant_formula,result.balance_formula,result.allowance_formula].filter(Boolean).map((formula,index)=><p key={index}>{formula}</p>)}
        </>}
        {Object.entries(result.rules.formulae).map(([key,text])=><p key={key}>{text}</p>)}
      </details>}
    </CalculationRuleBasis>}
  </section>
}
