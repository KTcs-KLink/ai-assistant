import {dataQueryForQuestion,kstToday,type CalculationDataQuery} from './calculationData'

export interface LeaveBalanceReply {
  kind:'leave_balance';status:'found'|'unavailable';provider:'SUPABASE_SYNTHETIC'|'LOCAL_PERSONAL_SYNTHETIC';synthetic:true;llm_calls:0
  access_scope?:'SELF';identity_bound?:boolean
  employee_label:string;as_of:string;dataset_version:string;snapshot_id:string;text:string
  totals:{granted_minutes:number;used_minutes:number;remaining_minutes:number;standard_day_minutes:number}|null
  entries:{entry_id:string;grant_batch_id:string;event_type:'grant'|'use'|'cancel_use';quantity_minutes:number;effective_date:string;expires_at:string;source_revision:string}[]
  excluded:{pending:number;future:number;expired:number}
}

export function leaveBalanceQuery(question:string,previous:CalculationDataQuery|null,today=kstToday()):CalculationDataQuery {
  const base=previous?{...previous,period:today.slice(0,7)}:null
  return {...dataQueryForQuestion('leave',question,base,today),include_cash:false,work_dates:null}
}

export function leaveDays(minutes:number,standardMinutes:number):string {
  return (minutes/standardMinutes).toFixed(4).replace(/\.?0+$/,'')
}

export function checkedLeaveBalance(value:LeaveBalanceReply):LeaveBalanceReply {
  const fail=()=>{throw new Error('DB 연차 조회 결과의 기준일과 수량을 확인하지 못했어요.')}
  const integer=(n:unknown):n is number=>Number.isSafeInteger(n) && Number(n)>=0
  if (!value || value.kind!=='leave_balance' || !['found','unavailable'].includes(value.status) ||
    !['SUPABASE_SYNTHETIC','LOCAL_PERSONAL_SYNTHETIC'].includes(value.provider) || value.synthetic!==true || value.llm_calls!==0 ||
    (value.provider==='LOCAL_PERSONAL_SYNTHETIC' && (value.access_scope!=='SELF' || value.identity_bound!==true)) ||
    typeof value.employee_label!=='string' || !value.employee_label.trim() || value.employee_label.length>120 ||
    !/^\d{4}-\d{2}-\d{2}$/.test(value.as_of) || !/^[a-f0-9]{64}$/.test(value.snapshot_id) ||
    typeof value.text!=='string' || !value.text.trim() || value.text.length>500 ||
    !value.excluded || ![value.excluded.pending,value.excluded.future,value.excluded.expired].every(integer) ||
    !Array.isArray(value.entries) || value.entries.length>200) return fail()
  const seen=new Set<string>()
  for(const row of value.entries){
    if (!row || typeof row.entry_id!=='string' || !row.entry_id || seen.has(row.entry_id) ||
      !['grant','use','cancel_use'].includes(row.event_type) || !integer(row.quantity_minutes) ||
      !/^\d{4}-\d{2}-\d{2}$/.test(row.effective_date) || !/^\d{4}-\d{2}-\d{2}$/.test(row.expires_at) ||
      row.effective_date>value.as_of || row.expires_at<value.as_of) return fail()
    seen.add(row.entry_id)
  }
  if(value.status==='unavailable'){if(value.totals!==null)return fail();return value}
  const totals=value.totals
  if (!totals || !Object.values(totals).every(integer) || totals.standard_day_minutes<=0 || totals.standard_day_minutes>1440 ||
      totals.remaining_minutes!==totals.granted_minutes-totals.used_minutes || !value.entries.some(row=>row.event_type==='grant'))return fail()
  const granted=value.entries.reduce((n,row)=>n+(row.event_type==='grant'?row.quantity_minutes:0),0)
  const used=value.entries.reduce((n,row)=>n+(row.event_type==='use'?row.quantity_minutes:row.event_type==='cancel_use'?-row.quantity_minutes:0),0)
  if(granted!==totals.granted_minutes || used!==totals.used_minutes || used<0 || used>granted)return fail()
  return value
}
