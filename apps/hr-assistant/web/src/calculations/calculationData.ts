import type { CalculationKind } from './classifyCalculation'
import type { CalculationFormValues } from './calculationForm'

export interface CalculationDataQuery {
  kind: CalculationKind
  scenario: 'complete' | 'missing_night' | 'unverified_wage'
  period: string
  work_dates?: string[] | null
  include_cash: boolean
}
export interface DataField {path:string;label:string;type:'boolean'|'minutes'|'weekday'|'day_type'|'number';maximum:number}
export interface CalculationDataSource {
  access_scope?: 'SELF';
  identity_bound?: boolean;
  provider:'SUPABASE_SYNTHETIC'|'LOCAL_PERSONAL_SYNTHETIC'
  synthetic:true
  employee_label:string
  query:CalculationDataQuery
  snapshot_id:string
  fetched_at:string
  through:string
  warnings:string[]
  notice:string
  changed:boolean
  db_value_count:number
  manual_value_count:number
  editable_fields:DataField[]
  missing_fields:DataField[]
  payroll_components:{label:string;amount_krw:number;included:boolean|null}[]
}

const DATABASE_CALCULATION = /(?:db|데이터베이스)\s*(?:값|불러|조회|기반|로)|자료\s*불러/i
const WORK_WAGE_AMOUNT = /(?:(?:월|시간(?:당)?)?\s*통상\s*임금|월\s*(?:급여|급)|(?:통상\s*)?시급)\s*(?:[은는이가을를]\s*)?[:=]?\s*\d[\d,.]*\s*(?:원|만|천)/

export function isCalculationDatabaseRequest(text: string): boolean {
  return DATABASE_CALCULATION.test(text)
}

export function hasManualWorkWage(text: string): boolean {
  const normalized = text.normalize('NFKC')
  return !isCalculationDatabaseRequest(normalized) && WORK_WAGE_AMOUNT.test(normalized)
}

export function kstToday():string {
  return new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Seoul',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date())
}

export function leaveCashMode(text:string):boolean|null {
  if (/(?:연차\s*수당|휴가\s*보상금|환산액?)\s*(?:은|는|을|를)?\s*(?:말고|빼고|제외|없이|계산하지)/.test(text)
    || /(?:잔여\s*연차|남은\s*연차|연차|일수|잔여)\s*만/.test(text)) return false
  if (/연차\s*수당|휴가\s*보상금|환산|금액|원으로/.test(text)) return true
  if (/잔여\s*연차|남은\s*연차|남은\s*일수|연차\s*(?:잔여|일수|(?:를|도)?\s*계산)/.test(text)) return false
  return /얼마/.test(text)?true:null
}

export function applyQuestionToDataQuery(query:CalculationDataQuery,text:string,explicitQuery=false):CalculationDataQuery {
  // Reload buttons keep the calculation mode selected in their explicit query.
  if (explicitQuery) return query
  const cash=query.kind==='leave'?leaveCashMode(text):null
  return cash===null?query:{...query,include_cash:cash}
}

export function dataQueryForQuestion(kind:CalculationKind,text:string,base?:CalculationDataQuery|null,today=kstToday()):CalculationDataQuery {
  let period=base?.period ?? today.slice(0,7)
  if (/이번\s*달|이번\s*월/.test(text)) period=today.slice(0,7)
  if (/지난\s*달|전월/.test(text)) {
    const [year,month]=today.split('-').map(Number)
    period=month===1?`${year-1}-12`:`${year}-${String(month-1).padStart(2,'0')}`
  }
  const dates:string[]=[]
  if(kind==='work') {
    for(const match of text.matchAll(/(20\d{2})[-./년]\s*(\d{1,2})[-./월]\s*(\d{1,2})일?/g)) {
      if(/기준일\s*$/.test(text.slice(0,match.index))) continue
      dates.push(`${match[1]}-${match[2].padStart(2,'0')}-${match[3].padStart(2,'0')}`)
    }
    if(!dates.length)for(const match of text.matchAll(/(?<!\d)(\d{1,2})월\s*(\d{1,2})일/g))dates.push(`${today.slice(0,4)}-${match[1].padStart(2,'0')}-${match[2].padStart(2,'0')}`)
    if(!dates.length && /오늘|어제|그제/.test(text)) {
      const date=new Date(today+'T12:00:00Z');date.setUTCDate(date.getUTCDate()-(/그제/.test(text)?2:/어제/.test(text)?1:0));dates.push(date.toISOString().slice(0,10))
    }
  }
  if(dates.length) {
    period=dates[0].slice(0,7)
    if(dates.some(day=>day.slice(0,7)!==period)) throw new Error('임금 기준월이 다른 근무는 월별로 나눠 계산해 주세요.')
  } else {
    const month=/(20\d{2})[-./년]\s*(\d{1,2})(?:월|\b)/.exec(text)
    if(month && !(kind==='leave' && /입사/.test(text))) period=`${month[1]}-${month[2].padStart(2,'0')}`
    else if(!month && !(kind==='leave' && /입사/.test(text))) {
      const monthOnly=/(?<!\d)(\d{1,2})월/.exec(text)
      if(monthOnly)period=`${today.slice(0,4)}-${monthOnly[1].padStart(2,'0')}`
    }
  }
  return applyQuestionToDataQuery({kind,scenario:base?.scenario ?? 'complete',period,work_dates:dates.length?[...new Set(dates)]:null,include_cash:false},text)
}

export function formValue(values:CalculationFormValues,path:string):unknown {
  let current:unknown=values
  for(const part of path.split('.')) current=Array.isArray(current)?current[Number(part)]:(current as Record<string,unknown>)?.[part]
  return current
}

export function setFormValue(values:CalculationFormValues,path:string,value:unknown):void {
  const parts=path.split('.');let current:unknown=values
  for(const part of parts.slice(0,-1))current=Array.isArray(current)?current[Number(part)]:(current as Record<string,unknown>)[part]
  if(Array.isArray(current))current[Number(parts.at(-1))]=value
  else (current as Record<string,unknown>)[parts.at(-1)!]=value
}
