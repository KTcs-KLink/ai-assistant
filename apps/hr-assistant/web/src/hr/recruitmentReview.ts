import { HR, request } from './api';

export const REVIEW = HR + '/work/recruitment-review';
const ID = /^[a-f0-9]{32}$/;
const SHA = /^[a-f0-9]{64}$/;
export type IntakeReceipt = { channel: 'website' | 'email'; received_at: string };
export const INTAKE_CHANNELS = {website: '홈페이지 접수', email: '이메일 접수'} as const;
export const EMAIL_HOLD_LABELS = {
  notice_code: '메일 제목에서 공고 코드를 하나로 확인하지 못했어요.',
  notice: '접수 당시 게시된 승인 공고 또는 접수 기간을 확인하지 못했어요.',
  sender: '회신 주소를 확인하지 못했어요.',
  thread_reply: '회신 또는 자동 응답 메일이에요. 메일함에서 확인해 주세요.',
  no_files: '첨부 서류가 없어요.',
  files: '첨부 파일 형식이나 파일 내용을 확인하지 못했어요.',
  size: '메일 또는 첨부 용량 한도를 넘었어요.',
  message_missing: '메일함에서 원본을 확인하지 못했어요.',
} as const;
export interface RecruitmentCriteria {
  notice_id: string; notice_revision: number; title: string; criteria_sha256: string;
  requirements: {criterion_id: string; text: string}[];
  required_documents: {requirement_id: string; document_type: string}[];
  documents_confirmed: boolean; documents_text: string;
  source: 'approved_notice_snapshot'; approved_at: string; synthetic: true;
}
export interface RecruitmentReviewCatalog {
  kind: 'recruitment_review'; synthetic: true; access_scope: 'assigned_recruitment_only';
  initial_view?: 'triage';
  held_notice_versions?: number;
  criteria: RecruitmentCriteria[];
  applications: {application_id: string; candidate_reference: string; notice_id: string; notice_revision: number}[];
  email_holds?: {uid: number; received_at: string; hold_reason: keyof typeof EMAIL_HOLD_LABELS}[];
}
export interface SubmittedDocument {
  document_id: string; requirement_id: string; filename: string; source_file_sha256: string;
  extraction_state: 'readable' | 'partial' | 'unreadable'; extraction_sha256: string;
  masked: true; original_url: string;
  pages: {page: number | null; location: string; text: string; text_sha256: string; method: string}[];
}
export interface RecruitmentApplication {
  application_id: string; candidate_reference: string; notice_id: string; notice_revision: number;
  criteria: RecruitmentCriteria; documents: SubmittedDocument[]; latest_assessment_id: string | null;
  receipt?: IntakeReceipt | null;
  unassigned_documents?: number;
  synthetic: true; access_scope: 'assigned_recruitment_only';
}
export interface ReviewEvidence {
  document_id: string; source_file_sha256: string; page: number | null; location: string;
  quote: string; quote_sha256: string; text_sha256: string; method: string;
  masked: true; access_scope: 'assigned_recruitment_only';
}
export interface RecruitmentSupplementEmail {
  subject: string;
  body: string;
  draft_sha256: string;
  missing_documents: RecruitmentCriteria['required_documents'];
  sender: string | null;
  reply_to: string | null;
  recipient_hint?: string | null;
  delivery: {
    status: 'sending' | 'accepted' | 'failed' | 'unknown';
    recipient: string;
    updated_at: string;
  } | null;
}
export interface RecruitmentAssessment {
  assessment_result: {
    assessment_id: string; application_id: string; notice_id: string; notice_revision: number;
    criteria_sha256: string; document_sha256s: string[]; human_review_status: 'pending' | 'reviewed';
    items: {criterion_id: string; text: string; state: 'supported' | 'contradicted' | 'needs_review'; reason: string; evidence: ReviewEvidence[]}[];
  };
  document_checks: {requirement_id: string; document_type: string; state: 'received' | 'missing' | 'partial' | 'unreadable'; reason: string; document_ids: string[]}[];
  input_fingerprint: string; freshness: 'current' | 'stale'; use_model: boolean;
  criteria: RecruitmentCriteria; generation: {status: string; llm_calls: number; message?: string};
  notice: string; automatic_decision: false; synthetic: true; reviewed_at: string | null;
  supplement_email?: RecruitmentSupplementEmail | null;
}

export const TRIAGE_LABELS = {
  record_check: '접수 기록 확인',
  assignment_check: '첨부 종류 확인',
  missing_documents: '서류 보완',
  reading_check: '판독 확인',
  criteria_check: '요건 확인',
  ready_for_review: '담당자 검토 가능',
} as const;
export type TriageQueue = keyof typeof TRIAGE_LABELS;
export const QUALIFICATION_LABELS = {
  matched: '충족 근거 확인',
  differences_found: '기준 차이 확인',
  needs_review: '근거 확인 대기',
  not_applicable: '해당 요건 없음',
  record_check: '접수 기록 확인',
} as const;
export type QualificationGroup = keyof typeof QUALIFICATION_LABELS;
export interface QualificationRule {
  rule_id: string;
  criterion_id: string;
  kind: 'career' | 'certificate' | 'manual';
  text: string;
}
export interface QualificationWeightPlan {
  revision: number;
  rule_set_sha256: string;
  points: {rule_id: string; points: number}[] | null;
}
interface QualificationCheck {
  rule_id: string;
  state: RecruitmentAssessment['assessment_result']['items'][number]['state'];
  reason: string;
  weight: number;
}
export interface QualificationScore {
  score: number | null;
  maximum_score: number | null;
  group: Exclude<QualificationGroup, 'record_check'>;
  input_fingerprint: string;
  weight_total: number;
  checks: QualificationCheck[];
}
interface QualificationEvidence extends QualificationScore {
  application_id: string;
  criteria_sha256: string;
  checks: (QualificationCheck & {evidence: (ReviewEvidence & {requirement_id: string})[]})[];
}
export interface RecruitmentTriageRow {
  application_id: string;
  candidate_reference: string;
  queue: TriageQueue;
  readiness_score: number | null;
  document_checks: Pick<RecruitmentAssessment['document_checks'][number], 'requirement_id' | 'state'>[];
  criterion_checks: Pick<RecruitmentAssessment['assessment_result']['items'][number], 'criterion_id' | 'state'>[];
  qualification: QualificationScore | null;
  review_status: 'not_started' | 'pending' | 'reviewed' | 'stale' | null;
  issue: string | null;
  receipt?: IntakeReceipt | null;
  unassigned_documents?: number;
}
export interface RecruitmentTriageResult {
  kind: 'recruitment_triage';
  criteria: RecruitmentCriteria;
  rows: RecruitmentTriageRow[];
  scoring_method: 'receipt_and_readability_v1';
  qualification_method: 'approved_career_and_certificate_v1';
  qualification_rules: QualificationRule[];
  qualification_weights: QualificationWeightPlan;
  checked_at: string;
  automatic_decision: false;
  synthetic: true;
  access_scope: 'assigned_recruitment_only';
}

function validCriteria(c: RecruitmentCriteria) {
  return c && ID.test(c.notice_id) && Number.isInteger(c.notice_revision) && c.notice_revision > 0 && SHA.test(c.criteria_sha256)
    && c.source === 'approved_notice_snapshot' && c.synthetic === true && typeof c.title === 'string'
    && typeof c.documents_confirmed === 'boolean' && Array.isArray(c.requirements) && c.requirements.length <= 3
    && c.requirements.every(r => typeof r.criterion_id === 'string' && typeof r.text === 'string')
    && Array.isArray(c.required_documents) && c.required_documents.length <= 12
    && c.required_documents.every(d => /^D\d+$/.test(d.requirement_id) && typeof d.document_type === 'string');
}

function validReceipt(receipt: IntakeReceipt | null | undefined) {
  return receipt == null || Object.hasOwn(INTAKE_CHANNELS, receipt.channel) && Number.isFinite(Date.parse(receipt.received_at));
}

export function checkedReviewCatalog(c: RecruitmentReviewCatalog): RecruitmentReviewCatalog {
  if (c?.kind !== 'recruitment_review' || c.synthetic !== true || c.access_scope !== 'assigned_recruitment_only'
    || (c.initial_view !== undefined && c.initial_view !== 'triage')
    || (c.held_notice_versions !== undefined && (!Number.isSafeInteger(c.held_notice_versions) || c.held_notice_versions < 0))
    || !Array.isArray(c.criteria) || !c.criteria.every(validCriteria) || !Array.isArray(c.applications)
    || !c.applications.every(a => ID.test(a.application_id) && ID.test(a.notice_id) && Number.isInteger(a.notice_revision)
      && typeof a.candidate_reference === 'string')
    || (c.email_holds !== undefined && (!Array.isArray(c.email_holds) || c.email_holds.length > 20 || !c.email_holds.every(
      hold => Number.isSafeInteger(hold.uid) && hold.uid > 0 && Number.isFinite(Date.parse(hold.received_at))
        && Object.hasOwn(EMAIL_HOLD_LABELS, hold.hold_reason))))) throw new Error('채용 검토 목록을 확인하지 못했어요.');
  return c;
}

function validQualificationRules(rules: QualificationRule[], criteria: RecruitmentCriteria) {
  return Array.isArray(rules) && rules.every((rule, index) => rule?.rule_id === 'Q' + (index + 1)
    && ['career', 'certificate', 'manual'].includes(rule.kind) && typeof rule.text === 'string' && rule.text.length > 0
    && ['career', 'requirements'].includes(rule.criterion_id)
    && criteria.requirements.some(source => source.criterion_id === rule.criterion_id && source.text.includes(rule.text)));
}

function validWeightPlan(plan: QualificationWeightPlan, rules: QualificationRule[]) {
  if (!plan || !SHA.test(plan.rule_set_sha256) || !Number.isSafeInteger(plan.revision) || plan.revision < 0) return false;
  if (plan.revision === 0) return plan.points === null;
  return Array.isArray(plan.points) && plan.points.length === rules.length
    && plan.points.every((entry, index) => entry?.rule_id === rules[index].rule_id
      && Number.isInteger(entry.points) && entry.points >= 0 && entry.points <= 100)
    && plan.points.reduce((total, entry) => total + entry.points, 0) === 100;
}

function validQualification(fit: QualificationScore | null, rules: QualificationRule[], weights: number[]) {
  if (!fit || !SHA.test(fit.input_fingerprint) || !Array.isArray(fit.checks) || fit.checks.length !== rules.length
    || !fit.checks.every((check, index) => check?.rule_id === rules[index].rule_id
      && check.weight === weights[index]
      && ['supported', 'contradicted', 'needs_review'].includes(check.state) && typeof check.reason === 'string'
      && check.reason.length > 0 && (rules[index].kind !== 'manual' || check.state === 'needs_review'))) return false;
  const total = weights.reduce((sum, weight) => sum + weight, 0);
  const supported = fit.checks.filter(check => check.state === 'supported').reduce((sum, check) => sum + check.weight, 0);
  const pending = fit.checks.filter(check => check.state === 'needs_review').reduce((sum, check) => sum + check.weight, 0);
  const score = total > pending ? Math.floor(100 * supported / total) : null;
  const maximum = score === null ? null : Math.floor(100 * (supported + pending) / total);
  const group = !rules.length ? 'not_applicable' : fit.checks.some(check => check.state === 'contradicted') ? 'differences_found'
    : fit.checks.some(check => check.state === 'needs_review') ? 'needs_review' : 'matched';
  return fit.score === score && fit.maximum_score === maximum && fit.weight_total === total && fit.group === group;
}

function validTriageRow(row: RecruitmentTriageRow, criteria: RecruitmentCriteria, rules: QualificationRule[], weights: number[]) {
  if (!row || !ID.test(row.application_id) || typeof row.candidate_reference !== 'string'
    || !Object.hasOwn(TRIAGE_LABELS, row.queue)
    || !Array.isArray(row.document_checks) || !Array.isArray(row.criterion_checks) || !validReceipt(row.receipt)) return false;
  if (row.queue === 'record_check') return row.readiness_score === null && row.review_status === null
    && typeof row.issue === 'string' && !row.document_checks.length && !row.criterion_checks.length && row.qualification === null;
  if (!row.review_status || !['not_started','pending','reviewed','stale'].includes(row.review_status) || row.issue !== null
    || row.document_checks.length !== criteria.required_documents.length
    || row.criterion_checks.length !== criteria.requirements.length
    || new Set(row.document_checks.map(item => item.requirement_id)).size !== row.document_checks.length
    || new Set(row.criterion_checks.map(item => item.criterion_id)).size !== row.criterion_checks.length
    || !row.document_checks.every(item => ['received','missing','partial','unreadable'].includes(item.state)
      && criteria.required_documents.some(doc => doc.requirement_id === item.requirement_id))
    || !validQualification(row.qualification, rules, weights)
    || !row.criterion_checks.every(item => ['supported','contradicted','needs_review'].includes(item.state)
      && criteria.requirements.some(requirement => requirement.criterion_id === item.criterion_id))) return false;

  const total = row.document_checks.length;
  const received = row.document_checks.filter(item => item.state !== 'missing').length;
  const readable = row.document_checks.filter(item => item.state === 'received').length;
  const unassigned = row.unassigned_documents ?? 0;
  if (!Number.isInteger(unassigned) || unassigned < 0 || unassigned > 24
    || unassigned > 0 && row.receipt?.channel !== 'email') return false;
  if (unassigned) return row.queue === 'assignment_check' && row.readiness_score === null;
  const score = total ? Math.floor(100 * (received + readable) / (2 * total)) : null;
  const queue = received < total ? 'missing_documents' : readable < total ? 'reading_check'
    : row.criterion_checks.some(item => item.state !== 'supported') ? 'criteria_check' : 'ready_for_review';
  return row.readiness_score === score && row.queue === queue;
}

export function checkedTriage(value: RecruitmentTriageResult, expected: RecruitmentCriteria): RecruitmentTriageResult {
  if (value?.kind !== 'recruitment_triage' || value.synthetic !== true || value.automatic_decision !== false
    || value.access_scope !== 'assigned_recruitment_only' || value.scoring_method !== 'receipt_and_readability_v1'
    || value.qualification_method !== 'approved_career_and_certificate_v1'
    || !validCriteria(value.criteria) || !value.criteria.documents_confirmed
    || value.criteria.notice_id !== expected.notice_id || value.criteria.notice_revision !== expected.notice_revision
    || value.criteria.criteria_sha256 !== expected.criteria_sha256 || Number.isNaN(Date.parse(value.checked_at))
    || !validQualificationRules(value.qualification_rules, expected)
    || !validWeightPlan(value.qualification_weights, value.qualification_rules) || !Array.isArray(value.rows)) {
    throw new Error('승인 공고의 서류 분류 결과를 확인하지 못했어요.');
  }
  const weights = value.qualification_weights.points?.map(item => item.points) ?? value.qualification_rules.map(() => 1);
  if (!value.rows.every(row => validTriageRow(row, expected, value.qualification_rules, weights))
    || new Set(value.rows.map(row => row.application_id)).size !== value.rows.length) {
    throw new Error('승인 공고의 서류 분류 결과를 확인하지 못했어요.');
  }
  return value;
}

function noticeVersionPath(criteria: RecruitmentCriteria) {
  return REVIEW + '/notices/' + criteria.notice_id + '/versions/' + criteria.notice_revision;
}

export async function getRecruitmentTriage(criteria: RecruitmentCriteria, signal: AbortSignal) {
  const path = noticeVersionPath(criteria) + '/triage?' + new URLSearchParams({ criteria_sha256: criteria.criteria_sha256 });
  return checkedTriage(await request<RecruitmentTriageResult>(path, 'GET', undefined, signal), criteria);
}

export async function saveQualificationWeights(criteria: RecruitmentCriteria, rules: QualificationRule[],
  previous: QualificationWeightPlan, points: number[], signal: AbortSignal) {
  const entries = rules.map((rule, index) => ({rule_id: rule.rule_id, points: points[index]}));
  const plan = await request<QualificationWeightPlan>(noticeVersionPath(criteria) + '/qualification-weights', 'POST', {
    criteria_sha256: criteria.criteria_sha256,
    rule_set_sha256: previous.rule_set_sha256,
    expected_revision: previous.revision,
    points: entries,
    confirmed: true,
  }, signal);
  if (!validWeightPlan(plan, rules) || plan.rule_set_sha256 !== previous.rule_set_sha256
    || !plan.points || !plan.points.every((entry, index) => entry.points === points[index])
    || (plan.revision !== previous.revision && plan.revision !== previous.revision + 1)) {
    throw new Error('저장된 항목 배점을 확인하지 못했어요.');
  }
}

function validEvidence(e: ReviewEvidence) {
  return e && ID.test(e.document_id) && SHA.test(e.source_file_sha256) && SHA.test(e.quote_sha256)
    && SHA.test(e.text_sha256) && typeof e.quote === 'string' && e.quote.length > 0
    && (e.page === null || Number.isInteger(e.page) && e.page > 0) && typeof e.location === 'string'
    && e.masked === true && e.access_scope === 'assigned_recruitment_only';
}

export async function getQualificationEvidence(criteria: RecruitmentCriteria, applicationId: string,
  expected: QualificationScore, signal: AbortSignal) {
  const path = REVIEW + '/applications/' + applicationId + '/qualification-evidence?' + new URLSearchParams({
    criteria_sha256: criteria.criteria_sha256, input_fingerprint: expected.input_fingerprint,
  });
  const result = await request<QualificationEvidence>(path, 'GET', undefined, signal);
  if (result?.application_id !== applicationId || result.criteria_sha256 !== criteria.criteria_sha256
    || result.input_fingerprint !== expected.input_fingerprint || result.group !== expected.group
    || result.score !== expected.score || result.maximum_score !== expected.maximum_score || result.weight_total !== expected.weight_total
    || !Array.isArray(result.checks) || result.checks.length !== expected.checks.length
    || !result.checks.every((check, index) => check?.rule_id === expected.checks[index].rule_id
      && check.state === expected.checks[index].state && check.reason === expected.checks[index].reason
      && check.weight === expected.checks[index].weight
      && Array.isArray(check.evidence) && check.evidence.length <= 2
      && (check.state === 'needs_review' || check.evidence.length > 0)
      && check.evidence.every(e => validEvidence(e) && [...e.quote].length <= 180
        && (e.requirement_id === 'OTHER' || criteria.required_documents.some(doc => doc.requirement_id === e.requirement_id))))) {
    throw new Error('지원요건 점수와 제출서류 근거를 연결하지 못했어요.');
  }
  return result;
}

export function checkedApplication(a: RecruitmentApplication): RecruitmentApplication {
  if (!a || !ID.test(a.application_id) || !validCriteria(a.criteria) || a.notice_id !== a.criteria.notice_id
    || a.notice_revision !== a.criteria.notice_revision || a.synthetic !== true || a.access_scope !== 'assigned_recruitment_only'
    || typeof a.candidate_reference !== 'string' || (a.latest_assessment_id !== null && !ID.test(a.latest_assessment_id))
    || !validReceipt(a.receipt)
    || !Array.isArray(a.documents) || a.documents.length > 24 || !a.documents.every(d => ID.test(d.document_id)
      && (d.requirement_id === 'OTHER' || d.requirement_id === 'UNASSIGNED' && a.receipt?.channel === 'email'
        || a.criteria.required_documents.some(item => item.requirement_id === d.requirement_id))
      && SHA.test(d.source_file_sha256) && SHA.test(d.extraction_sha256) && d.masked === true
      && ['readable','partial','unreadable'].includes(d.extraction_state)
      && d.original_url === REVIEW + '/documents/' + d.document_id + '/original'
      && Array.isArray(d.pages) && d.pages.length <= 20 && d.pages.every(p => (p.page === null || Number.isInteger(p.page) && p.page > 0)
        && typeof p.text === 'string' && typeof p.location === 'string' && SHA.test(p.text_sha256)))
    || (a.unassigned_documents ?? 0) !== a.documents.filter(d => d.requirement_id === 'UNASSIGNED').length)
    throw new Error('지원서와 서류 근거를 확인하지 못했어요.');
  return a;
}

function validSupplementEmail(assessment: RecruitmentAssessment) {
  const draft = assessment.supplement_email;
  if (!draft) return true;
  const missing = assessment.document_checks.filter(check => check.state === 'missing');
  return assessment.freshness === 'current' && missing.length > 0
    && typeof draft.subject === 'string' && typeof draft.body === 'string' && SHA.test(draft.draft_sha256)
    && (draft.recipient_hint == null || typeof draft.recipient_hint === 'string')
    && Array.isArray(draft.missing_documents) && draft.missing_documents.length === missing.length
    && missing.every((check, index) => draft.missing_documents[index]?.requirement_id === check.requirement_id
      && draft.missing_documents[index]?.document_type === check.document_type)
    && (draft.sender === null ? draft.reply_to === null : typeof draft.sender === 'string' && typeof draft.reply_to === 'string')
    && (draft.delivery === null || (draft.delivery
      && ['sending', 'accepted', 'failed', 'unknown'].includes(draft.delivery.status)
      && typeof draft.delivery.recipient === 'string' && typeof draft.delivery.updated_at === 'string'));
}

export function checkedAssessment(a: RecruitmentAssessment, application: RecruitmentApplication): RecruitmentAssessment {
  const r = a?.assessment_result;
  if (!r || !ID.test(r.assessment_id) || r.application_id !== application.application_id
    || r.notice_id !== application.notice_id || r.notice_revision !== application.notice_revision
    || r.criteria_sha256 !== application.criteria.criteria_sha256 || !SHA.test(a.input_fingerprint)
    || !['current','stale'].includes(a.freshness) || !['pending','reviewed'].includes(r.human_review_status)
    || a.synthetic !== true || a.automatic_decision !== false || !Array.isArray(a.document_checks)
    || a.document_checks.length !== application.criteria.required_documents.length
    || new Set(a.document_checks.map(d => d.requirement_id)).size !== a.document_checks.length
    || !Array.isArray(r.document_sha256s) || !r.document_sha256s.every(s => SHA.test(s))
    || (a.freshness === 'current' && [...r.document_sha256s].sort().join(',') !== application.documents.map(d => d.source_file_sha256).sort().join(','))
    || !a.generation || typeof a.generation.status !== 'string' || typeof a.notice !== 'string'
    || !Array.isArray(r.items) || r.items.length !== application.criteria.requirements.length
    || new Set(r.items.map(i => i.criterion_id)).size !== r.items.length
    || !r.items.every(item => application.criteria.requirements.some(c => c.criterion_id === item.criterion_id && c.text === item.text)
      && ['supported','contradicted','needs_review'].includes(item.state) && typeof item.reason === 'string'
      && Array.isArray(item.evidence) && (item.state === 'needs_review' || item.evidence.length > 0)
      && item.evidence.every(e => validEvidence(e)
        && (a.freshness === 'stale' || application.documents.some(d => d.document_id === e.document_id
          && d.source_file_sha256 === e.source_file_sha256 && d.pages.some(p => p.page === e.page
            && p.text_sha256 === e.text_sha256 && p.text.includes(e.quote))))))
    || !a.document_checks.every(d => ['received','missing','partial','unreadable'].includes(d.state)
      && application.criteria.required_documents.some(c => c.requirement_id === d.requirement_id)
      && typeof d.reason === 'string' && Array.isArray(d.document_ids) && d.document_ids.every(id => ID.test(id))
      && (d.state === 'missing' ? d.document_ids.length === 0 : d.document_ids.length > 0))
    || !validSupplementEmail(a)) throw new Error('공고 기준과 검토 결과의 근거를 확인하지 못했어요.');
  return a;
}
export async function getReviewCatalog(signal?: AbortSignal) {
  return checkedReviewCatalog(await request<RecruitmentReviewCatalog>(REVIEW + '/catalog', 'GET', undefined, signal));
}
