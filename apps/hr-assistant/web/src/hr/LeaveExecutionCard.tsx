import {useEffect,useState} from 'react';
import {AlertCircle,ArrowRight,CheckCircle2,Circle,RefreshCw,ShieldCheck} from 'lucide-react';
import {request} from './api';
import {WORK,type WorkItem} from './employeeWork';
import {checkedLeaveExecution,leaveDays,type LeaveExecution,type WorkflowStep} from './leaveAutomation';
import {useLeaveWorkflow} from './useLeaveWorkflow';
import './leave-automation.css';

export function WorkflowSteps({steps}:{steps:WorkflowStep[]}) {
  return <ol className="leave-workflow-steps">{steps.map(step=><li key={step.key} className={step.state}>
    <span className="leave-step-icon" aria-hidden="true">{step.state==='done'?<CheckCircle2 size={17}/>:step.state==='error'?<AlertCircle size={17}/>:<Circle size={17}/>}</span>
    <div><strong>{step.title}</strong><small>{step.detail}</small></div>
    <span className="leave-step-state">{step.state==='done'?'확인 완료':step.state==='error'?'확인 필요':'대기'}</span>
  </li>)}</ol>;
}
const continues=(value:LeaveExecution)=>value.status==='awaiting_approval';
export function LeaveExecutionCard({item,onState}:{item:WorkItem;onState?:(status:string,revision:number)=>void}) {
  const {value,error,loading,refresh}=useLeaveWorkflow(item.id,item.revision,'execution',checkedLeaveExecution,continues);
  const [confirmed,setConfirmed]=useState(false);
  const [busy,setBusy]=useState(false);
  const [repairError,setRepairError]=useState('');
  useEffect(()=>{ if(value) onState?.(value.application_status,value.revision); },[value?.application_status,value?.revision,onState]);
  async function repair() {
    if(!value || !confirmed || busy) return;
    setBusy(true);setRepairError('');
    try {
      checkedLeaveExecution(await request<LeaveExecution>(`${WORK}/items/${item.id}/execution/repair`,'POST',{
        revision:value.revision,confirmed:true,
      }));
      setConfirmed(false);refresh();
    } catch(reason) { setRepairError(reason instanceof Error?reason.message:'반영 기록을 다시 확인해 주세요.'); }
    finally { setBusy(false); }
  }
  return <section className="leave-execution" aria-label="휴가 승인·반영 진행">
    <div className="leave-feature-heading"><div><span className="leave-eyebrow"><ShieldCheck size={13}/> 처리 결과 대조</span>
      <h4>{!error && value?.status==='completed'?'승인한 휴가가 기록에 반영됐어요.':'승인부터 기록 반영까지 한눈에.'}</h4></div>
      <button type="button" className="leave-refresh" onClick={refresh} disabled={loading||busy} aria-label="휴가 반영 결과 다시 대조"><RefreshCw size={14}/>{loading?'대조 중':'다시 대조'}</button></div>
    {error?<p role="alert" className="employee-work-error">{error}</p>:value?<>
      {value.impact && <div className="leave-impact" aria-label={value.impact.projected?'승인 후 예상 연차 변화':'승인 당시 연차 변화'}>
        <div><small>{value.impact.projected?'현재 잔여':'승인 당시 잔여'}</small><b>{leaveDays(value.impact.before_minutes,value.impact.standard_day_minutes)}<em>일</em></b></div>
        <div className="leave-impact-debit"><ArrowRight size={22}/><span>이번 신청 {leaveDays(value.impact.debit_minutes,value.impact.standard_day_minutes)}일</span></div>
        <div><small>{value.impact.projected?'승인되면 예상':'반영 직후'}</small><b>{leaveDays(value.impact.after_minutes,value.impact.standard_day_minutes)}<em>일</em></b></div>
      </div>}
      <WorkflowSteps steps={value.steps}/>
      {value.issues.length>0 && <p className="leave-review-note">{value.issues.join(' ')}</p>}
      {value.repair_available && <div className="leave-repair"><label><input type="checkbox" checked={confirmed} disabled={busy} onChange={event=>setConfirmed(event.target.checked)}/>
        저장된 승인 내역으로 근태·일정 반영을 다시 확인했습니다.</label><button type="button" className="employee-work-button" disabled={!confirmed||busy||loading} onClick={()=>void repair()}>
        {busy?'복구 결과 확인 중…':'승인 내역으로 다시 반영'}</button></div>}
      {value.applied_at && <small className="leave-feature-note">반영 시각 {new Date(value.applied_at).toLocaleString('ko-KR')}{value.repair_count?` · 대조 후 재반영 ${value.repair_count}회`:''}</small>}
    </>:<p role="status">승인 상태와 실제 저장 기록을 확인하고 있어요.</p>}
    {repairError && <p role="alert" className="employee-work-error">{repairError}</p>}
    <p className="leave-feature-note">본인 로컬 시연 원장·휴가 근태·개인 일정에 반영합니다. 실제 회사 시스템과 외부 캘린더는 연결 전입니다.</p>
  </section>;
}
