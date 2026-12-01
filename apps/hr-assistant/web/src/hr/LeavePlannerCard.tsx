import {useState} from 'react';
import {ArrowRight,CalendarDays,Sparkles} from 'lucide-react';
import {request} from './api';
import {WORK,checkedWorkReply,type WorkReply} from './employeeWork';
import {checkedLeavePlan,leaveDays,type LeavePlan,type LeavePlanOption} from './leaveAutomation';
import './leave-automation.css';

function MiniCalendar({option}:{option:LeavePlanOption}) {
  const padding=(new Date(option.rest_start+'T00:00:00Z').getUTCDay()+6)%7;
  return <div className="leave-plan-calendar" aria-label={`${option.rest_start}부터 ${option.rest_end}까지 휴식 계획`}>
    {['월','화','수','목','금','토','일'].map(label=><span className="leave-plan-weekday" key={label}>{label}</span>)}
    {Array.from({length:padding},(_,index)=><span aria-hidden="true" key={'pad'+index}/>)}
    {option.days.map(cell=><span key={cell.date} className={'leave-plan-day '+cell.kind}
      title={cell.date+' · '+(cell.kind==='leave'?'연차 사용':'시연 근무표 휴무')}>
      <b>{Number(cell.date.slice(-2))}</b><small>{cell.kind==='leave'?'연차':'휴무'}</small>
    </span>)}
  </div>;
}

export function LeavePlannerCard({initial,disabled,onPrepared}:{initial:LeavePlan;disabled:boolean;onPrepared:(reply:WorkReply)=>void}) {
  const [plan,setPlan]=useState(()=>checkedLeavePlan(initial));
  const [month,setMonth]=useState(initial.month);
  const [days,setDays]=useState(initial.leave_days?.toString() ?? '4');
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const current=month===plan.month && Number(days)===plan.leave_days;
  async function compare(event:React.FormEvent) {
    event.preventDefault();
    if (busy || disabled) return;
    setBusy(true);setError('');
    try {
      const result=checkedWorkReply(await request<WorkReply>(WORK+'/leave-plans','POST',{month,leave_days:Number(days)}));
      if (!result.planner) throw new Error('휴가 계획 응답이 없습니다.');
      setPlan(checkedLeavePlan(result.planner));
    } catch(reason) { setError(reason instanceof Error?reason.message:'휴가 계획을 비교하지 못했어요.'); }
    finally { setBusy(false); }
  }
  async function choose(option:LeavePlanOption) {
    if (busy || disabled || !current) return;
    setBusy(true);setError('');
    try {
      const prepared=checkedWorkReply(await request<WorkReply>(WORK+'/leave-plans/draft','POST',{
        plan_token:plan.plan_token,option_id:option.id,
      }));
      if (!prepared.draft) throw new Error('신청서를 준비하지 못했어요.');
      onPrepared(prepared);
    } catch(reason) { setError(reason instanceof Error?reason.message:'최신 일정으로 다시 비교해 주세요.'); }
    finally { setBusy(false); }
  }
  return <section className="leave-planner" aria-label="나의 휴가 계획 비교">
    <div className="leave-feature-heading"><div><span className="leave-eyebrow"><Sparkles size={13}/> 나의 휴가 플래너</span>
      <h4>쉬고 싶은 일수를, 실행할 수 있는 계획으로.</h4></div><span className="leave-mode">본인 시연 기록</span></div>
    <form className="leave-plan-inputs" onSubmit={event=>void compare(event)}>
      <label>대상 월<input aria-label="휴가 계획 대상 월" type="month" value={month} onChange={event=>setMonth(event.target.value)} required disabled={busy||disabled}/></label>
      <label>사용할 연차<select aria-label="비교할 연차 일수" value={days} onChange={event=>setDays(event.target.value)} disabled={busy||disabled}>
        {[1,2,3,4,5].map(value=><option key={value} value={value}>{value}일</option>)}
      </select></label>
      <button className="employee-work-button employee-work-primary" disabled={busy||disabled}>{busy?'기록 대조 중…':'휴가 계획 비교'}</button>
    </form>
    {!current && <p role="status">{plan.status==='input_required'?plan.text:'조건을 바꿨어요. 다시 비교하면 새 계획이 표시됩니다.'}</p>}
    {current && plan.status==='ready' && <>
      <div className="leave-plan-summary"><CalendarDays size={20}/><span>연차 <strong>{plan.leave_days}일</strong>로 최대 <strong>{plan.options[0].rest_days}일</strong> 연속 휴식 후보</span></div>
      <div className="leave-plan-options">{plan.options.map((option,index)=><article key={option.id} className="leave-plan-option">
        <div className="leave-option-heading"><span>{index===0?'가장 긴 휴식':'다른 일정'}</span><b>{option.rest_days}일 휴식</b></div>
        <p className="leave-plan-dates">{option.rest_start.slice(5)} — {option.rest_end.slice(5)}</p>
        <MiniCalendar option={option}/>
        <p className="leave-impact-mini">잔여 {leaveDays(plan.before_minutes!,plan.standard_day_minutes!)}일 <ArrowRight size={13}/>
          <strong>승인되면 {leaveDays(option.remaining_after_minutes,plan.standard_day_minutes!)}일</strong></p>
        <button type="button" className="employee-work-button" disabled={busy||disabled} onClick={()=>void choose(option)}>이 계획으로 신청서 준비 <ArrowRight size={13}/></button>
      </article>)}</div>
      <p className="leave-plan-legend"><i className="leave-legend-used"/> 연차 사용 <i className="leave-legend-off"/> 시연 근무표 휴무 · 선택 시 일정·잔여량을 다시 대조합니다.</p>
    </>}
    {current && plan.status!=='ready' && <p role="status">{plan.text}</p>}
    {error && <p role="alert" className="employee-work-error">{error}</p>}
    <p className="leave-feature-note">{plan.notice} 선택만으로 신청·차감하지 않습니다.</p>
  </section>;
}
