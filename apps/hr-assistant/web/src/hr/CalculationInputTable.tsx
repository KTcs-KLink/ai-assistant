import { useState, type FormEvent, type ReactNode } from 'react'
import {
  minutesFromInput, timeForInput, usedHours,
  type CalculationFormValues, type CommonValues, type LeaveFormValues, type WorkDayValues, type WorkFormValues,
} from '../calculations/calculationForm'

interface Props {
  values: CalculationFormValues
  submit: (values: CalculationFormValues) => void
  disabled: boolean
  readOnly?: boolean
}
interface CommonDraft { asOf: string; wage: string; confirmed: boolean }
const commonDraft = (values: CommonValues): CommonDraft => ({asOf:values.as_of,wage:values.monthly_ordinary_wage ?? '',confirmed:values.ordinary_wage_confirmed})
function commonValues(draft: CommonDraft, wageRequired: boolean): CommonValues {
  if (wageRequired && draft.wage && !/^\d+(?:\.\d{1,2})?$/.test(draft.wage)) throw new Error('통상임금은 원 단위 숫자로 입력해 주세요.')
  return {as_of:draft.asOf,monthly_ordinary_wage:wageRequired ? draft.wage || null : null,ordinary_wage_confirmed:wageRequired && draft.confirmed}
}

function FieldRow({label,children,hint}: {label:string;children:ReactNode;hint?:string}) {
  return <tr><th scope="row">{label}</th><td>{children}{hint && <small>{hint}</small>}</td></tr>
}
function CommonRows({draft,change,wageRequired,readOnly=false,hourly=false}: {draft:CommonDraft;change:(draft:CommonDraft)=>void;wageRequired:boolean;readOnly?:boolean;hourly?:boolean}) {
  const wageLabel = hourly ? '통상시급' : '월 통상임금'
  return <>
    <FieldRow label="계산 기준일"><input aria-label="계산 기준일" type="date" required min="1960-01-01" max="2100-12-31" value={draft.asOf} onChange={event=>change({...draft,asOf:event.target.value})}/></FieldRow>
    {wageRequired && <>
      <FieldRow label={wageLabel} hint="원 단위로 입력하세요. 총급여·기본급과 다를 수 있습니다."><span className="chat-table-unit"><input aria-label={wageLabel} type="number" required min="0.01" max="100000000" step="0.01" inputMode="decimal" placeholder={readOnly?'미확인':hourly?'예: 20000':'예: 3135000'} value={draft.wage} onChange={event=>change({...draft,wage:event.target.value,confirmed:false})}/><span>{hourly?'원/시간':'원'}</span></span></FieldRow>
      <FieldRow label="임금 확인"><label className="chat-table-check"><input type="checkbox" required checked={draft.confirmed} onChange={event=>change({...draft,confirmed:event.target.checked})}/>입력 금액을 {wageLabel}으로 확인했습니다.</label></FieldRow>
    </>}
  </>
}
function BasicTable({children}: {children:ReactNode}) {
  return <table className="chat-input-table"><caption>계산 기본 정보</caption><thead><tr><th scope="col">항목</th><th scope="col">입력값</th></tr></thead><tbody>{children}</tbody></table>
}
function SubmitRow({readOnly,error}: {readOnly:boolean;error:string}) {
  return <>{error && <p className="chat-table-error" role="alert">{error}</p>}{!readOnly && <button className="chat-table-submit" type="submit">입력값 확인</button>}</>
}

interface DayDraft { key:string; date:string; type:WorkDayValues['day_type']; actual:string; overtime:string; night:string }
const dayDraft = (day?: WorkDayValues): DayDraft => ({key:crypto.randomUUID(),date:day?.worked_on ?? '',type:day?.day_type ?? null,actual:timeForInput(day?.actual_minutes ?? null),overtime:timeForInput(day?.overtime_minutes ?? null),night:timeForInput(day?.night_minutes ?? null)})

function WorkTable({values,submit,disabled,readOnly=false}: Props & {values:WorkFormValues}) {
  const [hourly,setHourly] = useState(values.hourly_ordinary_wage != null)
  const [common,setCommon] = useState(()=>({...commonDraft(values),wage:values.hourly_ordinary_wage ?? values.monthly_ordinary_wage ?? ''}))
  const [month,setMonth] = useState(values.wage_reference_month)
  const [week,setWeek] = useState(values.week_start_weekday == null ? '' : String(values.week_start_weekday))
  const [days,setDays] = useState(()=>values.days.map(dayDraft))
  const [error,setError] = useState('')
  function update(key:string,patch:Partial<DayDraft>) {setError('');setDays(previous=>previous.map(day=>day.key===key?{...day,...patch}:day))}
  function confirm(event:FormEvent) {
    event.preventDefault();setError('')
    try {
      const dates=days.map(day=>day.date)
      if (new Set(dates).size!==dates.length) throw new Error('같은 근무일은 한 행에 합쳐 입력해 주세요.')
      const base = commonValues(common,true)
      submit({...base,monthly_ordinary_wage:hourly?null:base.monthly_ordinary_wage,
        hourly_ordinary_wage:hourly?base.monthly_ordinary_wage:null,
        kind:'work',wage_reference_month:month,week_start_weekday:week===''?null:Number(week),
        days:days.map((day,index)=>{
          const actual=minutesFromInput(day.actual,`${index+1}행 실근무`)
          if (actual===0) throw new Error(`${index+1}행 실근무시간은 0보다 커야 합니다.`)
          return {worked_on:day.date || null,day_type:day.type,actual_minutes:actual,
            overtime_minutes:day.type==='holiday'?0:minutesFromInput(day.overtime,`${index+1}행 연장`),
            night_minutes:minutesFromInput(day.night,`${index+1}행 야간`,480)}
        })})
    } catch (reason) {setError(reason instanceof Error?reason.message:'입력값을 확인해 주세요.')}
  }
  return <form className="chat-table-form" aria-label="근무수당 일괄 입력" onSubmit={confirm}>
    <fieldset disabled={disabled || readOnly}>
      <legend className="p-sr-only">근무수당 계산 입력표</legend>
      <BasicTable>
        <FieldRow label="임금 입력 단위"><select aria-label="임금 입력 단위" value={hourly?'hourly':'monthly'} onChange={event=>{
          setHourly(event.target.value==='hourly')
          setCommon(previous=>({...previous,wage:'',confirmed:false}))
        }}><option value="monthly">월 통상임금</option><option value="hourly">통상시급</option></select></FieldRow>
        <CommonRows draft={common} change={setCommon} wageRequired readOnly={readOnly} hourly={hourly}/>
        <FieldRow label="임금 기준월"><input type="month" aria-label="임금 기준월" required min="1960-01" max={common.asOf.slice(0,7)} value={month} onChange={event=>setMonth(event.target.value)}/></FieldRow>
        <FieldRow label="1주 기산 요일" hint="회사에서 정한 요일을 선택하세요."><select aria-label="1주 기산 요일" required value={week} onChange={event=>setWeek(event.target.value)}><option value="">선택</option>{['월','화','수','목','금','토','일'].map((day,index)=><option key={day} value={index}>{day}요일</option>)}</select></FieldRow>
      </BasicTable>
      <p className="chat-table-hint">시간은 <b>10:30 = 10시간 30분</b>처럼 입력하세요. 해당 시간이 없으면 <b>0:00</b>을 입력하세요. 실근무는 휴게시간을 뺀 총시간입니다.</p>
      <div className="chat-table-scroll" role="region" aria-label="근무 내역 입력표" tabIndex={0}>
        <table className="chat-input-table chat-work-table"><caption>날짜별 근무 내역</caption><thead><tr>{['근무일','근무 구분','실근무시간','연장시간','야간시간','행 관리'].map(label=><th scope="col" key={label}>{label}</th>)}</tr></thead>
          <tbody>{days.map((day,index)=><tr key={day.key}>
            <td><input type="date" required min="1960-01-01" max={common.asOf} aria-label={`근무 ${index+1} 날짜`} value={day.date} onChange={event=>update(day.key,{date:event.target.value})}/></td>
            <td><select required aria-label={`근무 ${index+1} 구분`} value={day.type ?? ''} onChange={event=>update(day.key,{type:(event.target.value || null) as DayDraft['type'],...(event.target.value==='holiday'?{overtime:'0:00'}:{})})}><option value="">선택</option><option value="workday">통상근무일</option><option value="holiday">휴일</option></select></td>
            {(['actual','overtime','night'] as const).map((field,fieldIndex)=><td key={field}><input aria-label={`근무 ${index+1} ${['실근무시간','연장시간','야간시간'][fieldIndex]}`} type="text" required inputMode="decimal" maxLength={12} placeholder={readOnly?'미확인':'0:00'} disabled={field==='overtime' && day.type==='holiday'} value={day[field]} onChange={event=>update(day.key,{[field]:event.target.value})}/></td>)}
            <td><button type="button" aria-label={`근무 ${index+1} 행 삭제`} disabled={days.length===1} onClick={()=>setDays(previous=>previous.filter(item=>item.key!==day.key))}>삭제</button></td>
          </tr>)}</tbody>
        </table>
      </div>
      {!readOnly && <button className="chat-table-add" type="button" disabled={days.length>=62} onClick={()=>setDays(previous=>[...previous,dayDraft()])}>+ 근무일 추가</button>}
      <p className="chat-table-hint">휴일은 실근무시간에서 8시간 이내·초과분을 나눠 계산합니다. 야간은 22시~다음날 6시 중 실제 근무한 시간입니다.</p>
      <SubmitRow readOnly={readOnly} error={error}/>
    </fieldset>
  </form>
}

function LeaveTable({values,submit,disabled,readOnly=false}: Props & {values:LeaveFormValues}) {
  const [common,setCommon] = useState(()=>commonDraft(values))
  const [mode,setMode] = useState(values.mode)
  const [grant,setGrant] = useState(values.granted_days ?? '')
  const [usage,setUsage] = useState(values.used_hours == null ? '' : String(Number(values.used_hours)/8))
  const [unit,setUnit] = useState<'days'|'hours'>('days')
  const [hire,setHire] = useState(values.hire_date ?? '')
  const [attendance,setAttendance] = useState(values.attendance)
  const [months,setMonths] = useState(values.full_attendance_months == null ? '' : String(values.full_attendance_months))
  const [cash,setCash] = useState(values.wants_cash)
  const [error,setError] = useState('')
  function confirm(event:FormEvent) {
    event.preventDefault();setError('')
    try {submit({...commonValues(common,cash),kind:'leave',mode,granted_days:mode==='manual'?grant || null:null,
      used_hours:usedHours(usage,unit),hire_date:mode==='tenure'?hire || null:null,
      attendance:mode==='tenure'?attendance:'unknown',full_attendance_months:mode==='tenure' && months!==''?Number(months):null,wants_cash:cash})}
    catch(reason) {setError(reason instanceof Error?reason.message:'입력값을 확인해 주세요.')}
  }
  return <form className="chat-table-form" aria-label="연차 일괄 입력" onSubmit={confirm}><fieldset disabled={disabled || readOnly}>
    <legend className="p-sr-only">연차 계산 입력표</legend>
    <BasicTable>
      <FieldRow label="계산할 항목"><label className="chat-table-check"><input type="checkbox" checked={cash} onChange={event=>setCash(event.target.checked)}/>연차수당 환산액도 계산</label></FieldRow>
      <CommonRows draft={common} change={setCommon} wageRequired={cash} readOnly={readOnly}/>
      <FieldRow label="부여일수 확인"><select aria-label="연차 부여일수 입력 방식" value={mode} onChange={event=>setMode(event.target.value as LeaveFormValues['mode'])}><option value="manual">확인한 부여일수 직접 입력</option><option value="tenure">입사일·출근율로 산정</option></select></FieldRow>
      {mode==='manual' ? <FieldRow label="부여 연차" hint="같은 한 부여분의 확인된 일수를 입력하세요."><span className="chat-table-unit"><input aria-label="부여 연차" type="number" required min="0" max="60" step="0.0625" value={grant} onChange={event=>setGrant(event.target.value)}/><span>일</span></span></FieldRow> : <>
        <FieldRow label="입사일"><input aria-label="입사일" type="date" required min="1960-01-01" max={common.asOf} value={hire} onChange={event=>setHire(event.target.value)}/></FieldRow>
        <FieldRow label="직전 출근율"><select aria-label="직전 출근율" value={attendance} onChange={event=>setAttendance(event.target.value as LeaveFormValues['attendance'])}><option value="unknown">미확인 / 첫해 산정</option><option value="at_least_80">80% 이상</option><option value="below_80">80% 미만</option></select></FieldRow>
        <FieldRow label="완료한 개근월수" hint="첫해 또는 출근율 80% 미만 산정에 필요합니다."><span className="chat-table-unit"><input aria-label="완료한 개근월수" type="number" min="0" max="12" step="1" value={months} onChange={event=>setMonths(event.target.value)}/><span>개월</span></span></FieldRow>
      </>}
      <FieldRow label="사용한 연차" hint="같은 부여분의 사용량입니다. 사용하지 않았으면 0을 입력하세요. 1일 = 8시간으로 환산합니다."><span className="chat-table-unit"><input aria-label="사용한 연차" type="number" required min="0" max={unit==='days'?60:480} step={unit==='days'?'0.0625':'0.5'} value={usage} onChange={event=>setUsage(event.target.value)}/><select aria-label="사용 연차 단위" value={unit} onChange={event=>{setUsage('');setUnit(event.target.value as 'days'|'hours')}}><option value="days">일</option><option value="hours">시간</option></select></span></FieldRow>
    </BasicTable>
    <SubmitRow readOnly={readOnly} error={error}/>
  </fieldset></form>
}

export function CalculationInputTable(props: Props) {
  return props.values.kind==='work' ? <WorkTable {...props} values={props.values}/> : <LeaveTable {...props} values={props.values}/>
}
