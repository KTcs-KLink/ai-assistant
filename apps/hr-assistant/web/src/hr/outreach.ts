import { request } from './api';
import { WORK } from './employeeWork';

export const OUTREACH = WORK + '/outreach';
export type OutreachStatus = 'draft' | 'awaiting_approval' | 'sending' | 'sent' | 'demo_sent' | 'uncertain' | 'failed' | 'cancelled';
export interface OutreachTurn { role: 'user' | 'assistant'; text: string }
export interface OutreachDelivery { mode: 'disabled' | 'demo' | 'smtp'; channel: 'gmail_email'; sender: string | null; ready: boolean; issues: string[] }
export interface OutreachDepartment { id: string; name: string; contact_name: string; email: string; verified: boolean; responsibilities: string }
export interface OutreachCatalog { departments: OutreachDepartment[]; directory_source: string; delivery: OutreachDelivery }
export interface OutreachSnapshot {
  channel?: 'gmail_email'; sender: string; recipient: string; recipient_name: string;
  department: string; department_id: string;
  directory_source: string; directory_revision: string; mode: 'demo' | 'smtp'; subject: string; body: string;
}
export interface OutreachDraft {
  id: string; revision: number; account: string; channel: 'gmail_email'; status: OutreachStatus; status_label: string;
  department_id: string | null; subject: string; body: string; reason: string; notice: string;
  missing_information: string[]; evidence: { turn_id: string; quote: string }[];
  context: (OutreachTurn & { id: string })[]; delivery: OutreachDelivery;
  snapshot: OutreachSnapshot | null; content_digest: string | null; approval_expires_at: number | null;
  review_token?: string; approved_at: string | null; sent_at: string | null;
  generation: { method: string; model: string; input_tokens: number; llm_calls: number };
}
const statuses = new Set<OutreachStatus>(['draft','awaiting_approval','sending','sent','demo_sent','uncertain','failed','cancelled']);

export function checkedOutreach(value: OutreachDraft): OutreachDraft {
  if (!value || !/^[0-9a-f]{32}$/.test(value.id) || !Number.isSafeInteger(value.revision) || value.revision < 1
    || value.channel !== 'gmail_email' || !statuses.has(value.status) || typeof value.account !== 'string'
    || typeof value.subject !== 'string' || typeof value.body !== 'string'
    || !Array.isArray(value.missing_information) || !Array.isArray(value.evidence) || !Array.isArray(value.context)
    || typeof value.delivery?.ready !== 'boolean'
    || (value.status === 'awaiting_approval' && (!value.snapshot || !/^[0-9a-f]{64}$/.test(value.content_digest ?? '')))) {
    throw new Error('담당자 문의 초안의 응답을 확인하지 못했어요. 전송하지 않았어요.');
  }
  return value;
}

export async function prepareOutreach(turns: OutreachTurn[], signal: AbortSignal) {
  if (turns.length > 12 || turns.reduce((sum, turn) => sum + turn.text.length, 0) > 12000) {
    throw new Error('문의 맥락이 길어요. 새 대화에서 메일로 전달할 문의를 정리해 주세요. 기존 내용을 임의로 생략하지 않았어요.');
  }
  return checkedOutreach(await request<OutreachDraft>(OUTREACH + '/drafts', 'POST', { turns }, signal));
}
