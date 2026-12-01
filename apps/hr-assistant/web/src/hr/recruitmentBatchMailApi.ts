import { request } from './api';
import { REVIEW, type RecruitmentCriteria, type RecruitmentSupplementEmail } from './recruitmentReview';

const CHUNK_SIZE = 20;
const SHA = /^[a-f0-9]{64}$/;
const addressAtom = /^[A-Z0-9!#$%&'*+/=?^_\x60{|}~-]+$/i;
const domainLabel = /^[A-Z0-9](?:[A-Z0-9-]{0,61}[A-Z0-9])?$/i;

export const BATCH_PREVIEW_LABELS = {
  ready: '발송 준비', no_missing: '미제출 서류 없음', record_check: '접수 기록 확인 필요',
  already_sent: '이 누락 목록으로 이미 발송', sending: '발송 진행 중', unknown: '이전 발송 결과 확인 필요',
};
export const BATCH_SEND_LABELS = {
  accepted: '메일 서버 발송 완료', already_sent: BATCH_PREVIEW_LABELS.already_sent, sending: BATCH_PREVIEW_LABELS.sending,
  no_missing: BATCH_PREVIEW_LABELS.no_missing, record_check: BATCH_PREVIEW_LABELS.record_check,
  changed: '서류 또는 메일 내용이 바뀌어 발송 보류', failed: '발송 실패',
  unknown: '메일 서버 수락 여부 확인 필요', not_attempted: '이번 발송에서 미처리',
};

export interface BatchMailPreviewRow {
  application_id: string;
  candidate_reference: string;
  status: keyof typeof BATCH_PREVIEW_LABELS;
  input_fingerprint: string | null;
  draft: RecruitmentSupplementEmail | null;
  recipient_hint: string | null;
}
export interface BatchMailEntry {
  application_id: string;
  input_fingerprint: string;
  draft_sha256: string;
  recipient: string;
}
export interface BatchMailOutcome {
  application_id: string;
  recipient: string;
  status: keyof typeof BATCH_SEND_LABELS;
}

interface BatchResponse<Row> {
  criteria_sha256: string;
  rows: Row[];
}

export function isBatchMailAddress(value: string) {
  const [local, domain, extra] = value.trim().split('@');
  return extra === undefined && Boolean(local && domain) && value.trim().length <= 254 && local.length <= 64
    && local.split('.').every(part => addressAtom.test(part)) && domain.includes('.')
    && domain.split('.').every(part => domainLabel.test(part));
}

export function batchMailChunks<T>(rows: readonly T[]) {
  const chunks: T[][] = [];
  for (let offset = 0; offset < rows.length; offset += CHUNK_SIZE) chunks.push(rows.slice(offset, offset + CHUNK_SIZE));
  return chunks;
}

function batchPath(criteria: RecruitmentCriteria) {
  return REVIEW + '/notices/' + criteria.notice_id + '/versions/' + criteria.notice_revision + '/supplement-email-batch';
}

function matchingRows<Row extends {application_id: string}>(
  value: BatchResponse<Row>, criteria: RecruitmentCriteria, ids: string[],
) {
  return value?.criteria_sha256 === criteria.criteria_sha256 && Array.isArray(value.rows)
    && value.rows.length === ids.length && value.rows.every((row, index) => row?.application_id === ids[index]);
}

function validPreview(row: BatchMailPreviewRow, criteria: RecruitmentCriteria) {
  if (typeof row.candidate_reference !== 'string' || !Object.hasOwn(BATCH_PREVIEW_LABELS, row.status)) return false;
  if (row.status === 'no_missing' || row.status === 'record_check') {
    return row.draft === null && row.input_fingerprint === null && row.recipient_hint === null;
  }
  const draft = row.draft;
  return draft && row.input_fingerprint && SHA.test(row.input_fingerprint) && SHA.test(draft.draft_sha256)
    && typeof draft.subject === 'string' && typeof draft.body === 'string'
    && (draft.sender === null ? draft.reply_to === null : typeof draft.sender === 'string' && typeof draft.reply_to === 'string')
    && (row.recipient_hint === null || typeof row.recipient_hint === 'string' && isBatchMailAddress(row.recipient_hint))
    && Array.isArray(draft.missing_documents) && draft.missing_documents.length > 0
    && new Set(draft.missing_documents.map(doc => doc.requirement_id)).size === draft.missing_documents.length
    && draft.missing_documents.every(doc => criteria.required_documents.some(expected =>
      expected.requirement_id === doc.requirement_id && expected.document_type === doc.document_type));
}

export async function previewBatchMail(criteria: RecruitmentCriteria, ids: string[], signal: AbortSignal) {
  const value = await request<BatchResponse<BatchMailPreviewRow>>(batchPath(criteria) + '/preview', 'POST', {
    criteria_sha256: criteria.criteria_sha256, application_ids: ids,
  }, signal);
  if (!matchingRows(value, criteria, ids) || !value.rows.every(row => validPreview(row, criteria))) {
    throw new Error('지원서별 보완 메일을 확인하지 못했어요.');
  }
  return value.rows;
}

export async function sendBatchMail(criteria: RecruitmentCriteria, entries: BatchMailEntry[], signal: AbortSignal) {
  const value = await request<BatchResponse<BatchMailOutcome>>(batchPath(criteria) + '/send', 'POST', {
    criteria_sha256: criteria.criteria_sha256, entries, confirmed: true,
  }, signal);
  if (!matchingRows(value, criteria, entries.map(entry => entry.application_id))
    || !value.rows.every(row => Object.hasOwn(BATCH_SEND_LABELS, row.status) && typeof row.recipient === 'string')) {
    throw new Error('지원서별 발송 결과를 확인하지 못했어요.');
  }
  return value.rows;
}
