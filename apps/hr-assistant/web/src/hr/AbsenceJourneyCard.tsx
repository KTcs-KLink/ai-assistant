import {useEffect,useState} from 'react';
import {ArrowRight,ClipboardList,RefreshCw} from 'lucide-react';
import {request} from './api';
import {WORK,checkedWorkReply,type WorkItem,type WorkReply} from './employeeWork';
import {checkedAbsenceJourney,type AbsenceJourney} from './leaveAutomation';
import {WorkflowSteps} from './LeaveExecutionCard';
import {useLeaveWorkflow} from './useLeaveWorkflow';
import './leave-automation.css';

const continues=(value:AbsenceJourney)=>!['cancelled','returned','needs_review'].includes(value.status)
  && !(value.status==='return_approved' && value.tasks.length>0 && value.tasks.every(task=>task.state==='시연 처리 완료'));
export function AbsenceJourneyCard({item,onPrepared,onState}:{item:WorkItem;onPrepared?:(reply:WorkReply)=>void;onState?:(status:string,revision:number)=>void}) {
  const {value,error,loading,refresh}=useLeaveWorkflow(item.id,item.revision,'journey',checkedAbsenceJourney,continues);
  const [busy,setBusy]=useState(false);
  const [actionError,setActionError]=useState('');
  useEffect(()=>{ if(value?.application_status) onState?.(value.application_status,value.revision); },[value?.application_status,value?.revision,onState]);
  async function prepare(kind:'return'|'handover') {
    if(!value?.parent_id || !onPrepared || busy) return;
    setBusy(true);setActionError('');
    try {
      const prepared=checkedWorkReply(await request<WorkReply>(`${WORK}/items/${value.parent_id}/journey/draft`,'POST',{kind}));
      if(!prepared.draft) throw new Error('연결할 신청서를 준비하지 못했어요.');
      onPrepared(prepared);
    } catch(reason) { setActionError(reason instanceof Error?reason.message:'준비할 업무를 다시 확인해 주세요.'); }
    finally { setBusy(false); }
  }
  return <section className="leave-journey" aria-label="휴직부터 복직까지 진행">
    <div className="leave-feature-heading"><div><span className="leave-eyebrow"><ClipboardList size={13}/> 나의 휴직 여정</span>
      <h4>준비할 일부터, 돌아온 뒤 할 일까지.</h4></div><button type="button" className="leave-refresh" disabled={loading||busy} onClick={refresh} aria-label="휴직 복직 진행 상태 새로고침"><RefreshCw size={14}/>상태 확인</button></div>
    {error?<p role="alert" className="employee-work-error">{error}</p>:value?<>
      {value.start && value.end && <div className="leave-journey-dates"><span><small>{value.kind_label}</small><b>{value.start} — {value.end}</b></span>
        <span><small>{value.actual_return_on?'시연 승인 복직일':'시연 기본 복직 예정일'}</small><b>{value.actual_return_on ?? value.planned_return}</b></span></div>}
      <WorkflowSteps steps={value.steps}/>
      <p className="leave-review-note">휴직 자격·기간 한도·증빙의 최종 판단은 인사 검토가 필요합니다.</p>
      {value.tasks.length>0 && <div className="leave-task-list"><h5>실제로 등록된 시연 후속 업무</h5>{value.tasks.map(task=><div key={task.id} className={task.state==='시연 처리 완료'?'done':''}>
        <span><strong>{task.title}</strong><small>{task.team} · 시연 준비 목표일 {task.day}</small></span><b>{task.state==='시연 처리 완료'?'시연 처리 완료':'담당자 확인 대기'}</b>
      </div>)}</div>}
      {onPrepared && <div className="employee-work-actions">
        {value.can_handover && <button type="button" className="employee-work-button" disabled={busy} onClick={()=>void prepare('handover')}>인수인계서 준비 <ArrowRight size={13}/></button>}
        {value.can_return && <button type="button" className="employee-work-button employee-work-primary" disabled={busy} onClick={()=>void prepare('return')}>승인 기록으로 복직 신청서 준비 <ArrowRight size={13}/></button>}
      </div>}
      <p className="leave-feature-note">{value.notice} 후속 업무 등록은 외부 부서 전송이나 실제 권한·급여 변경을 뜻하지 않습니다.</p>
    </>:<p role="status">휴직 원장과 담당 업무 기록을 확인하고 있어요.</p>}
    {actionError && <p role="alert" className="employee-work-error">{actionError}</p>}
  </section>;
}
