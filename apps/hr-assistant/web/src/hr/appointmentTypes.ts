import type { WorkItem } from './employeeWork';

export const APPOINTMENTS = '/api/control/admin/appointments';
export const WORK_APPROVALS = '/api/control/admin/work-approvals';

export const ASSIGNMENT_LABELS = { department: '부서', position: '직책', role: '직무' } as const;
export type Assignment = Record<keyof typeof ASSIGNMENT_LABELS, string>;
export const assignmentKeys = Object.keys(ASSIGNMENT_LABELS) as (keyof Assignment)[];

export interface Appointment {
  id: string;
  batch_id: string | null;
  row: number | null;
  employee: string;
  employee_id: string;
  effective_on: string;
  approval: 'submitted' | 'returned' | 'approved' | 'cancelled';
  state: 'pending' | 'scheduled' | 'applied' | 'held' | 'cancelled';
  revision: number;
  previous: Assignment;
  target: Assignment;
  approved_at: string | null;
  applied_at: string | null;
  ledger_verified?: boolean;
  issue: string | null;
  notice_scope: 'self' | 'staff' | null;
  notice_at: string | null;
  reason?: string;
  tasks?: { task: string; team: string; state: string }[];
  events?: { event: string; actor: string; at: string }[];
}

export interface AppointmentBatch {
  id: string;
  submitted_at: string;
  items: Appointment[];
}

export type AppointmentNotice = Pick<Appointment, 'id' | 'employee' | 'effective_on' | 'previous' | 'target' | 'notice_scope' | 'notice_at'>;

export type EmployeeAppointmentTask = {
  id: 'read_notice' | 'prepare_handover';
  title: string;
  completed_at: string | null;
};

export type EmployeeAppointment = Appointment & { employee_tasks: EmployeeAppointmentTask[] };

export type AppointmentBoard = {
  mine: EmployeeAppointment[];
  notices: AppointmentNotice[];
  history: { day: string; assignment: Assignment }[];
  profile_changes: WorkItem[];
};

export type AppointmentInquiry = {
  id: string;
  item: string;
  body: string;
  state: string;
  team: string;
  reply: string;
  updated_at: string;
};

export interface AppointmentRoster {
  employees: { employee_id: string; name: string; current: Assignment }[];
  departments: string[];
  max_rows: number;
  as_of: string;
}

export interface AppointmentPreview {
  id: string | null;
  valid_count: number;
  invalid_count: number;
  rows: {
    row: number; employee_id: string; employee: string; fields: Record<string, string>;
    issues: string[]; previous?: Assignment; target?: Assignment;
  }[];
}

export function appointmentStatus(item: Appointment) {
  if (item.approval === 'returned') return '보완 요청';
  return {
    pending: '결재 대기', scheduled: '반영 예약', applied: '반영 완료',
    held: '반영 보류', cancelled: '취소',
  }[item.state];
}

export function assignmentSummary(value: Assignment) {
  return assignmentKeys.map(key => value[key]).join(' · ');
}
