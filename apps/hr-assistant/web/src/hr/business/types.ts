import type { PublicForm } from '../publicForm';

export const API = '/api/control/business';
export interface Actor { id: string; name: string; title: string; department: string; role: string }
export interface Source { provenance: string; title: string; publisher: string; source_version: string; source_url: string | null; ktcs_approved: false; applicability: string; files: Record<string, { sha256: string }>; reference_only?: boolean; reference_title?: string; reference_version?: string }
export interface ItemColumn { key: string; label: string; type: string; max_length?: number; required?: boolean }
export interface FormField { key: string; label: string; type: string; required: boolean; max_length: number; options: string[]; section: string; columns?: ItemColumn[]; max_rows?: number }
export interface Template { id: string; title: string; category: string; provenance: string; description: string; fields: FormField[]; source: Source; public_form_pdf?: boolean; public_form?: PublicForm | null }
export interface ChatTemplate { id: string; title: string; category: string; kind: 'employee' | 'report'; public_form?: PublicForm | null }
export interface Catalog {
  templates: Template[]; chat_templates: ChatTemplate[]; actors: Actor[]; switchable_actors?: string[];
  database_ingestion: 'HOLD'; mode: 'LOCAL_MOCK';
}
export interface Attachment { id: string; name: string; bytes: number; sha256: string }
export interface Document {
  id: string; title: string; template_id: string; kind: 'approval' | 'report'; fields: Record<string,string>;
  owner: string; status: string; revision: number; reviewers: string[]; references: string[]; visibility: string;
  step: number; created_at: string; updated_at: string; source: Source; attachments: Attachment[]; public_form_pdf?: boolean; public_form?: PublicForm | null;
  approvals: { actor: string; action: string; note: string; at: string; step: number }[];
  events: { at: string; actor: string; action: string; note: string }[];
  submitted_versions: { revision: number; at: string; title: string; fields: Record<string,string> }[];
  can_edit: boolean; can_approve: boolean; can_withdraw: boolean; folder_id?: string; occurrence?: string;
}
export interface Folder {
  id: string; title: string; description: string; template_id: string; privacy: string; operator: string;
  reporters: string[]; references: string[]; frequency: string; start_date: string; paused: boolean;
  revision: number; occurrences: string[]; can_manage: boolean; can_write: boolean; completion: Record<string,string[]>;
}
export interface Workspace { documents: Document[]; folders: Folder[] }
export interface Draft {
  template_id: string; kind: 'approval' | 'report'; folder_id?: string; occurrence?: string;
  chatFields?: Record<string, string>;
}
export const STATES: Record<string,string> = { draft:'임시저장',pending:'결재 진행',approved:'승인 완료',returned:'반려·보완',withdrawn:'회수',published:'보고 완료' };
export const PRIVACY: Record<string,string> = { department:'부서 공개',reporters:'보고자 간 공개',self:'보고자 간 비공개' };
export const FREQUENCY: Record<string,string> = {daily:'매일',weekly:'매주',monthly:'매월',ad_hoc:'수시'};
export function today() { return new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Seoul',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date()); }
export function dateTime(value: string) { return new Intl.DateTimeFormat('ko-KR',{timeZone:'Asia/Seoul',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(value)); }
