import { useState, type FormEvent } from 'react'
import type { CalculationFormValues } from '../calculations/calculationForm'
import { minutesFromInput,timeForInput } from '../calculations/calculationForm'
import { formValue,setFormValue,type CalculationDataSource } from '../calculations/calculationData'

export function CalculationDbInputs({source,values,disabled,submit,editing}: {source:CalculationDataSource;values:CalculationFormValues;disabled:boolean;submit:(values:CalculationFormValues)=>void;editing:boolean}) {
  const fields=editing?source.editable_fields:source.missing_fields
  const [draft,setDraft]=useState<Record<string,string|boolean>>(()=>Object.fromEntries(source.editable_fields.map(field=>{
    const value=formValue(values,field.path)
    return [field.path,field.type==='boolean'?!!value:field.type==='minutes'?timeForInput(value as number|null):value==null?'':String(value)]
  })))
  const [error,setError]=useState('')
  function change(path:string,value:string|boolean){setError('');setDraft(previous=>({...previous,[path]:value}))}
  function confirm(event:FormEvent){
    event.preventDefault();setError('')
    try {
      const next=structuredClone(values)
      for(const field of source.editable_fields) {
        const value=draft[field.path]
        if(field.type==='boolean')setFormValue(next,field.path,!!value)
        else if(field.type==='minutes'){
          const minutes=minutesFromInput(String(value),field.label,field.maximum)
          if(field.path.endsWith('actual_minutes') && minutes===0)throw new Error('실근무시간은 0보다 커야 합니다.')
          setFormValue(next,field.path,minutes)
        }else setFormValue(next,field.path,field.type==='weekday'?Number(value):String(value) || null)
      }
      submit(next)
    } catch(reason){setError(reason instanceof Error?reason.message:'입력값을 확인해 주세요.')}
  }
  if(!fields.length)return null
  return <form className="chat-table-form chat-missing-inputs" aria-label="계산에 필요한 값 입력" onSubmit={confirm}><fieldset disabled={disabled}>
    <legend className="p-sr-only">계산에 필요한 값</legend>
    <table className="chat-input-table"><caption>{editing?'직접 입력값 수정':'추가로 필요한 값'}</caption><thead><tr><th scope="col">확인할 항목</th><th scope="col">입력값</th></tr></thead><tbody>{fields.map(field=><tr key={field.path}><th scope="row">{field.label}</th><td>
      {field.type==='boolean'?<label className="chat-table-check"><input aria-label={'누락값 '+field.label} type="checkbox" required checked={!!draft[field.path]} onChange={event=>change(field.path,event.target.checked)}/>확인한 월 통상임금입니다.</label>
      :field.type==='weekday'?<select aria-label={'누락값 '+field.label} required value={String(draft[field.path])} onChange={event=>change(field.path,event.target.value)}><option value="">선택</option>{['월','화','수','목','금','토','일'].map((day,index)=><option key={day} value={index}>{day}요일</option>)}</select>
      :field.type==='day_type'?<select aria-label={'누락값 '+field.label} required value={String(draft[field.path])} onChange={event=>change(field.path,event.target.value)}><option value="">선택</option><option value="workday">통상근무일</option><option value="holiday">휴일</option></select>
      :<input aria-label={'누락값 '+field.label} type={field.type==='minutes'?'text':'number'} required min={field.path==='monthly_ordinary_wage'?'0.01':'0'} max={field.path==='monthly_ordinary_wage'?'100000000':undefined} step="any" maxLength={20} value={String(draft[field.path])} placeholder={field.type==='minutes'?'예: 2:00':'숫자로 입력'} onChange={event=>change(field.path,event.target.value)}/>}
      <small>{field.type==='minutes'?'시:분 형식입니다. 없으면 0:00을 입력하세요.':field.path==='monthly_ordinary_wage'?'원 단위의 확인된 통상임금만 입력하세요.':'직접 입력한 값으로 구분해 계산합니다.'}</small>
    </td></tr>)}</tbody></table>
    {error && <p role="alert" className="chat-table-error">{error}</p>}
    <button type="submit" className="chat-table-submit">입력값 확인</button>
  </fieldset></form>
}
