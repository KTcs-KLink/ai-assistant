export interface WorkflowStep { key: string; title: string; state: 'done' | 'waiting' | 'error'; detail: string }
export interface LeaveImpact { before_minutes: number; debit_minutes: number; after_minutes: number; standard_day_minutes: number; projected?: boolean }
export interface LeaveExecution {
  kind: 'leave_execution'; item_id: string; revision: number; synthetic: true; access_scope: 'SELF';
  provider: 'LOCAL_PERSONAL_SYNTHETIC'; external_system_connected: false; application_status: string;
  status: 'awaiting_approval' | 'completed' | 'needs_repair' | 'not_recorded' | 'stopped';
  repair_available: boolean; impact: LeaveImpact | null; issues: string[]; steps: WorkflowStep[];
  applied_at?: string; repair_count?: number;
}
export interface LeavePlanOption {
  id: string; start: string; end: string; rest_start: string; rest_end: string; rest_days: number;
  leave_days: number; debit_minutes: number; remaining_after_minutes: number;
  days: { date: string; kind: 'leave' | 'off' }[];
}
export interface LeavePlan {
  status: 'input_required' | 'ready' | 'no_match' | 'needs_review'; month: string; leave_days: number | null;
  options: LeavePlanOption[]; plan_token: string; notice: string; text: string; synthetic: true;
  external_system_connected: false; before_minutes?: number; standard_day_minutes?: number;
}
export interface JourneyTask { id: string; title: string; team: string; day: string; phase: string; state: string; request_id: string }
export interface AbsenceJourney {
  kind: 'absence_journey'; item_id: string; revision: number; synthetic: true; access_scope: 'SELF';
  external_system_connected: false; eligibility_verified: false; notice: string; text: string;
  status: string; parent_id?: string; kind_label?: string; start?: string; end?: string;
  application_status: string;
  planned_return?: string; actual_return_on?: string; steps: WorkflowStep[]; tasks: JourneyTask[];
  can_return: boolean; can_handover: boolean; missing?: string[];
}
const itemId = /^[a-f0-9]{32}$/;
const day = /^20\d{2}-\d{2}-\d{2}$/;
const month = /^20\d{2}-(?:0[1-9]|1[0-2])$/;
const safeMinutes = (value: number) => Number.isSafeInteger(value) && value >= 0;
function stepsValid(steps: WorkflowStep[]) {
  return Array.isArray(steps) && steps.length <= 8 && steps.every(row => typeof row.key === 'string'
    && typeof row.title === 'string' && typeof row.detail === 'string' && ['done','waiting','error'].includes(row.state));
}
export function checkedLeavePlan(value: LeavePlan): LeavePlan {
  if (!value || value.synthetic !== true || value.external_system_connected !== false || !month.test(value.month)
    || !['input_required','ready','no_match','needs_review'].includes(value.status)
    || typeof value.text !== 'string' || typeof value.notice !== 'string' || typeof value.plan_token !== 'string'
    || !Array.isArray(value.options) || value.options.length > 3
    || !value.options.every(row => /^[a-f0-9]{12}$/.test(row.id) && [row.start,row.end,row.rest_start,row.rest_end].every(x => day.test(x))
      && Number.isInteger(row.leave_days) && row.leave_days >= 1 && row.leave_days <= 5
      && Number.isInteger(row.rest_days) && row.rest_days >= row.leave_days && row.rest_days <= 16
      && safeMinutes(row.debit_minutes) && safeMinutes(row.remaining_after_minutes)
      && Array.isArray(row.days) && row.days.length === row.rest_days && row.days.every(cell => day.test(cell.date) && ['leave','off'].includes(cell.kind)))
    || (value.status === 'ready' && (!value.plan_token || !value.options.length
      || !safeMinutes(value.before_minutes!) || !Number.isSafeInteger(value.standard_day_minutes) || value.standard_day_minutes! <= 0))) {
    throw new Error('휴가 계획의 날짜와 계산값을 확인하지 못했어요. 다시 비교해 주세요.');
  }
  return value;
}
export function checkedLeaveExecution(value: LeaveExecution): LeaveExecution {
  const impact = value?.impact;
  if (!value || value.kind !== 'leave_execution' || value.synthetic !== true || value.access_scope !== 'SELF'
    || value.external_system_connected !== false || value.provider !== 'LOCAL_PERSONAL_SYNTHETIC'
    || !itemId.test(value.item_id) || !Number.isSafeInteger(value.revision) || !stepsValid(value.steps)
    || !['awaiting_approval','completed','needs_repair','not_recorded','stopped'].includes(value.status)
    || !Array.isArray(value.issues) || !value.issues.every(item => typeof item === 'string')
    || typeof value.repair_available !== 'boolean'
    || !['draft','submitted','approved','returned','cancelled'].includes(value.application_status)
    || (impact && (![impact.before_minutes,impact.debit_minutes,impact.after_minutes].every(safeMinutes)
      || !Number.isSafeInteger(impact.standard_day_minutes) || impact.standard_day_minutes <= 0))) {
    throw new Error('저장된 반영 결과를 확인하지 못했어요. 다시 대조해 주세요.');
  }
  return value;
}
export function checkedAbsenceJourney(value: AbsenceJourney): AbsenceJourney {
  if (!value || value.kind !== 'absence_journey' || value.synthetic !== true || value.access_scope !== 'SELF'
    || value.external_system_connected !== false || value.eligibility_verified !== false || !itemId.test(value.item_id)
    || !stepsValid(value.steps) || typeof value.notice !== 'string' || typeof value.text !== 'string'
    || !['draft','submitted','approved','returned','cancelled'].includes(value.application_status)
    || !Array.isArray(value.tasks) || value.tasks.length > 16
    || !value.tasks.every(task => typeof task.title === 'string' && typeof task.team === 'string' && typeof task.state === 'string'
      && typeof task.id === 'string' && day.test(task.day) && itemId.test(task.request_id))
    || typeof value.can_return !== 'boolean' || typeof value.can_handover !== 'boolean'
    || ((value.can_return || value.can_handover) && !itemId.test(value.parent_id ?? ''))) {
    throw new Error('휴직·복직 진행 기록을 확인하지 못했어요. 새로고침해 주세요.');
  }
  return value;
}
export function leaveDays(minutes: number, standard: number) {
  return new Intl.NumberFormat('ko-KR',{maximumFractionDigits:4}).format(minutes/standard);
}
