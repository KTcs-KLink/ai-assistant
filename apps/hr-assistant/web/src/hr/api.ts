import type { CalculationRuleBasis, CalculationRuleSource } from "../calculations/chatCalculation";

export type Decision = "eligible" | "needs_review" | "ineligible";
export interface EmployeeProfile {
  employment_consent: boolean;
  family_consent: boolean;
  hire_date: string | null;
  employment_type: "regular" | "fixed_term" | "part_time" | null;
  children_ages: number[] | null;
  household_size: number | null;
}
export interface HrSession {
  mode: "reference" | "demo" | "supabase";
  name: string;
  chat_history_key?: string;
  chat_history_expires_at?: number;
  identity_provider?: 'LOCAL_PERSONAL_DEMO' | null;
  account_id?: string | null;
  portal_role?: 'employee' | 'hr_staff' | 'reference';
  data_scope?: 'SELF' | 'NONE';
  data_scenario?: 'complete' | 'missing_night' | 'unverified_wage' | null;
  company_welfare?: boolean;
  company_session_key?: string | null;
  production_eligibility_verified: boolean;
}
export function isHrStaff(session: HrSession | null): boolean {
  return session?.data_scope === 'SELF' && session.portal_role === 'hr_staff';
}
export interface WelfareConnection {
  employee_login_enabled: boolean;
  policy_files_configured: boolean;
}
export interface Configuration {
  demo_enabled: boolean;
  local_evidence_configured: boolean;
  llm_configured: boolean;
  supabase: {
    status: string;
    auth_reachable?: boolean;
    database_reachable?: boolean;
    error_code?: string;
    message: string;
  };
}
export interface PolicySource {
  id: string;
  company: string;
  title: string;
  section: string;
  version: string;
  quote: string;
  sha256: string;
  path?: string;
}
export interface HrBenefit {
  id: string;
  title: string;
  category: string;
  value: string;
  status: Decision;
  situation_match?: "self_report_matches" | "unknown" | "difference";
  reasons: string[];
  checks: {
    id: string;
    label: string;
    state: "pass" | "unknown" | "fail";
    reason: string;
  }[];
  exceptions: string[];
  checklist: string[];
  source: PolicySource;
  sources?: PolicySource[];
  policy_version: string;
  policy_sha256: string;
  as_of: string;
  deadline: string | null;
  form_id: string | null;
  synthetic: boolean;
  production_verified: boolean;
  application_enabled: boolean;
  policy_approval_verified: boolean;
}
export interface Catalog {
  company: string;
  synthetic: boolean;
  cards: HrBenefit[];
  counts: Record<Decision, number>;
  conditions_revision: string;
  production_eligibility_verified: boolean;
  configuration_required: boolean;
  actual_submission_enabled: boolean;
  profile_source: string;
  decision_scope: string;
}
export interface Preparation {
  id: string;
  benefit_id: string;
  title: string;
  policy_sha256: string;
  policy_version: string;
  conditions_revision: string;
  checklist: string[];
  checked: number[];
  stale: boolean;
  submitted: boolean;
  form_id: string | null;
}
export interface OfficialForm {
  id: string;
  title: string;
  preparation_items: string[];
  official_available: boolean;
  status: string;
  download_path: string | null;
  version: string | null;
  notice: string;
}
export interface Research {
  company: string;
  source_count: number;
  document_count: number;
  human_approved_count: number;
  ktcs_applicable: boolean;
  method: string;
  source_scope?: "baseline" | "expanded";
  review_only_count?: number;
}
export interface Readiness {
  production_ready: boolean;
  approved_policy_count: number;
  official_form_count: number;
  gates: { priority: number; ready: boolean; code: string; message: string }[];
  research: Research;
  actual_submission_enabled: boolean;
  note: string;
}
export interface Updates {
  enabled: boolean;
  updates: { benefit_id: string; kind: string; message: string }[];
  synthetic?: boolean;
  external_notifications_sent: boolean;
}
export interface EvidenceSource {
  id: string;
  title: string;
  section: string;
  text: string;
  sha256: string;
  source_file_sha256?: string;
  version: string;
  company: string;
  employee_scope: string;
  review_status: string;
  human_approved: boolean;
  effective_status: string;
  ktcs_applicable: boolean;
  answer_eligible?: boolean;
  review_only?: boolean;
  source_mapping_verified?: boolean;
  used_for_generation?: boolean;
  source_role?: string | null;
  source_context?: string | null;
  access_scope?: 'SELF';
  uploaded_document_id?: string;
  page_start?: number;
  page_end?: number;
  original_url?: string;
}
export function isUploadedSource(source: EvidenceSource) {
  return source.company === 'USER_UPLOAD' && source.access_scope === 'SELF'
    && typeof source.uploaded_document_id === 'string' && /^[a-f0-9]{32}$/.test(source.uploaded_document_id)
    && new RegExp('^UP-'+source.uploaded_document_id+'-[0-9]{4}$').test(source.id)
    && /^[a-f0-9]{64}$/.test(source.source_file_sha256 ?? '')
    && source.version === 'uploaded:'+source.source_file_sha256 && source.source_role === 'uploaded_reference'
    && Number.isSafeInteger(source.page_start) && Number.isSafeInteger(source.page_end)
    && source.page_start! >= 1 && source.page_end! >= source.page_start! && source.page_end! <= 20
    && source.original_url === HR+'/documents/'+source.uploaded_document_id+'/original#page='+source.page_start
    && source.human_approved === false && source.ktcs_applicable === false
    && source.answer_eligible === true && source.review_only === false && source.source_mapping_verified === true;
}
export interface EvidenceResults extends Research {
  results: EvidenceSource[];
}
export interface ReviewExcerpt {
  id: string;
  title: string;
  section: string;
  text: string;
  window_id: string;
  source_range: [number, number];
  company: "KEPCO";
  ktcs_applicable: false;
  human_approved: false;
  answer_eligible: false;
  review_only: true;
  source_mapping_verified: true;
  excerpt_only: true;
  hold_reasons: string[];
  needs_layout_review: boolean;
  source_scope_decision: string;
}
export interface ReviewEvidenceResults {
  company: "KEPCO";
  ktcs_applicable: false;
  human_approved: false;
  answer_eligible: false;
  used_for_generation: false;
  method: "source_only_fts5_bm25";
  notice: string;
  results: ReviewExcerpt[];
}
export interface SourceCondition {
  source_id: string;
  title: string;
  section: string;
  quote: string;
  start: number;
  end: number;
  source_sha256: string;
  quote_sha256: string;
  kind: "ORIGINAL_SOURCE_PARAGRAPH_NOT_GENERATED";
  human_approved: boolean;
}
export interface RetrievedChunk {
  chunk_id: string;
  source_id: string;
  start: number;
  end: number;
  text: string;
  sha256: string;
  source_sha256: string;
  rank: number;
  similarity: number;
}
export interface RetrievalTrace {
  method: string;
  company?: string;
  source_count?: number;
  source_scope?: "baseline" | "expanded" | "uploaded";
  document_ids?: string[];
  access_scope?: 'SELF';
  pipeline_version?: string;
  review_only_count?: number;
  human_approved_count?: number;
  ktcs_applicable?: boolean;
  status?: string;
  embedding?: {
    model: string;
    revision: string;
    dimension: number;
    computed: boolean;
    cached: boolean;
    location: string;
    elapsed_ms: number;
  } | null;
  index?: { window_count: number; source_count: number; read_only: boolean };
  matches?: RetrievedChunk[];
  source_unit_ids?: string[];
  lexical_fallback?: boolean;
}
export interface RetrievalStatus {
  method: string;
  ready: boolean;
  query_embedding: boolean;
  configured?: boolean;
  semantic?: boolean;
  source_scope?: "baseline" | "expanded";
  model?: string;
  index?: { window_count: number; source_count: number; read_only: boolean };
  message?: string;
}
export interface QuestionUnderstanding {
  status: "ready" | "needs_clarification" | "out_of_scope";
  intents: string[];
  interpreted_as: string;
  employment: "unspecified" | "regular" | "non_regular" | "executive" | "mixed";
  explicit_conditions: string[];
  clarification: string;
  original_question_preserved: boolean;
  employee_profile_sent?: boolean;
  eligibility_decision?: boolean;
  context_used?: boolean;
  context_conditions?: { origin: "history"; turn: number; quote: string }[];
  context_topics?: { origin: "history"; turn: number; quote: string }[];
}
export interface ConversationMemoryPolicy {
  enabled: boolean;
  version: string;
  temporary: boolean;
  same_session_only: boolean;
  questions_only: boolean;
  assistant_answers_stored: boolean;
  persistent: boolean;
  ttl_seconds: number;
  max_turns: number;
  max_chars: number;
  reset_required_on_overflow: boolean;
}
export interface ConversationMemory extends ConversationMemoryPolicy {
  stored_turns: number;
  stored_chars: number;
  remaining_turns: number;
  remaining_chars: number;
  overflow_requires_reset: boolean;
  current_question_stored: boolean;
}
export interface HrAnswer {
  company: string;
  ktcs_applicable: boolean;
  human_approved: boolean;
  employee_data_sent: boolean;
  status: "answered" | "needs_review";
  paragraphs: {
    text: string;
    citations: { source_id: string; quote: string }[];
  }[];
  missing_information: string[];
  sources: EvidenceSource[];
  notice: string;
  validation?: string;
  answer_method?: string;
  cache?: {
    hit: true; version: "hr-source-answer-cache-20261117-v2";
    key_sha256: string; scope_sha256: string; origin_method: string;
    created_at: number; expires_at: number; frequency: number;
    model_api_calls: 0; source_rechecked: true; match: "curated_alias" | "normalized_exact";
  };
  local_response?: {
    kind: "greeting" | "guardrail" | "service" | "out_of_scope";
    rule_id: string;
    policy_version: "hr-chat-preflight-20261123-v3";
    model_api_calls: 0;
  };
  general_response?: {
    basis: "MODEL_KNOWLEDGE_NO_RETRIEVAL";
    live_information_verified: false;
    employee_data_used: false;
  };
  calculation_reference?: {
    scope: "CALCULATION_RULE_REFERENCE_ONLY";
    topic?: "night_allowance";
    general_rag_eligibility_changed: false;
    basis: CalculationRuleBasis;
  };
  quote_method?: string;
  generated_text_withheld?: boolean;
  source_conditions?: SourceCondition[];
  condition_coverage?: string;
  condition_review_required?: string[];
  partial_verified_text?: boolean;
  provider_calls?: { phase: string }[];
  review_search_available?: boolean;
  held_documents?: string[];
  semantic_review?: { independent: boolean; human_approved: boolean };
  retrieval?: RetrievalTrace;
  understanding?: QuestionUnderstanding;
  conversation_id?: string;
  conversation_memory?: ConversationMemory;
  conversation_context?: {
    status: "none" | "new_topic" | "follow_up" | "reset_required";
    history_turns: number;
    used_turns: number[];
    assistant_answers_used: boolean;
    history_as_evidence: boolean;
    current_question_preserved: boolean;
  };
  prompt_metadata?: {
    version: string;
    prompts: Record<"intent" | "answer" | "review" | "memory", { sha256: string }>;
    general_prompt_sha256?: string;
  };
}
export class HrError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}
export const ROOT = "/api/benefits";
export const HR = ROOT + "/hr";
export const TEAM_CHAT = "/api/team-demo/assistant";
export async function request<T>(
  path: string,
  method = "GET",
  body?: unknown,
  signal?: AbortSignal,
  onResponse?: (response: Response) => void,
): Promise<T> {
  if (!path.startsWith(ROOT + "/") && path !== TEAM_CHAT)
    throw new HrError(0, "허용된 인사 기능 주소가 아닙니다.");
  try {
    const form = body instanceof FormData;
    const response = await fetch(path, {
      method,
      credentials: "include",
      cache: "no-store",
      headers:
        body === undefined || form
          ? { Accept: "application/json" }
          : { "Content-Type": "application/json", Accept: "application/json" },
      body: body === undefined ? undefined : form ? body : JSON.stringify(body),
      signal: signal ?? AbortSignal.timeout(20000),
    });
    if (response.status === 204) return undefined as T;
    const data = await response.json().catch(() => null);
    if (!response.ok)
      throw new HrError(
        response.status,
        typeof data?.detail === "string"
          ? data.detail
          : response.status === 422
            ? "입력한 조건의 형식과 범위를 확인해 주세요."
            : "인사 서비스에서 요청을 완료하지 못했어요. 연결 상태를 확인해 주세요.",
      );
    if (!data || typeof data !== "object")
      throw new HrError(0, "인사 서비스 응답을 확인하지 못했어요.");
    onResponse?.(response);
    return data as T;
  } catch (error) {
    if (
      error instanceof HrError ||
      (error instanceof DOMException && error.name === "AbortError")
    )
      throw error;
    throw new HrError(
      0,
      "인사 서비스에 연결하지 못했어요. 연결을 확인한 뒤 다시 시도해 주세요.",
    );
  }
}
export function checkedCatalog(value: Catalog): Catalog {
  if (
    !Array.isArray(value.cards) ||
    typeof value.conditions_revision !== "string" ||
    !value.counts ||
    value.cards.some(
      (card) =>
        !["eligible", "needs_review", "ineligible"].includes(card.status) ||
        typeof card.id !== "string" ||
        typeof card.title !== "string" ||
        typeof card.value !== "string" ||
        !Array.isArray(card.reasons) ||
        !Array.isArray(card.checks) ||
        !Array.isArray(card.checklist) ||
        !card.source ||
        typeof card.source.quote !== "string" ||
        !/^[a-f0-9]{64}$/.test(card.policy_sha256),
    )
  ) {
    throw new HrError(
      0,
      "추천 응답의 필수 조건·출처·버전을 확인하지 못했어요. 다시 조회해 주세요.",
    );
  }
  return value;
}
export function isConversationId(value: unknown): value is string {
  return typeof value === "string" && /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(value);
}
export function conversationQuestion(question: string, id: string | null) {
  if (id !== null && !isConversationId(id)) throw new HrError(0, "대화 기억을 확인할 수 없어요. 새 대화를 시작해 주세요.");
  return id ? { question, conversation_id: id } : { question };
}
export async function clearConversation(id: string): Promise<void> {
  if (!isConversationId(id)) throw new HrError(0, "대화 기억을 확인할 수 없어요.");
  await request(HR + "/conversations/" + encodeURIComponent(id), "DELETE", undefined, AbortSignal.timeout(15000));
}
export function checkedConversationPolicy(value: unknown): ConversationMemoryPolicy | null {
  if (value === undefined || value === null) return null;
  const policy = value as ConversationMemoryPolicy;
  if (typeof policy !== "object" || typeof policy.enabled !== "boolean" ||
      typeof policy.version !== "string" || !policy.version.length || policy.version.length > 100 ||
      policy.temporary !== true || policy.same_session_only !== true || policy.questions_only !== true ||
      policy.assistant_answers_stored !== false || policy.persistent !== false ||
      policy.reset_required_on_overflow !== true ||
      !Number.isSafeInteger(policy.ttl_seconds) || policy.ttl_seconds < 1 || policy.ttl_seconds > 86400 ||
      !Number.isSafeInteger(policy.max_turns) || policy.max_turns < 1 || policy.max_turns > 32 ||
      !Number.isSafeInteger(policy.max_chars) || policy.max_chars < 1 || policy.max_chars > 16000)
    throw new HrError(0, "임시 대화 기억 정책을 확인하지 못했어요.");
  return policy;
}

async function checkedCalculationReference(value: HrAnswer): Promise<void> {
  const fail = () => new HrError(0, "수당 기준의 원문·버전을 확인하지 못해 안내를 표시하지 않았어요.");
  const reference = value.calculation_reference;
  const basis = reference?.basis;
  const night = reference?.topic === "night_allowance";
  const sourceIds = night ? ["night_window", "allowance_table"] : ["cash_conditions"];
  const catalogPath = night ? "/api/calculators/work-allowance/rules" : "/api/calculators/leave/rules";
  const phases = value.provider_calls?.map(call => call.phase).join(",");
  if (value.answer_method !== "VERIFIED_CALCULATION_RULE_REFERENCE" ||
      value.validation !== "CALCULATION_RULE_SOURCE_CHECKED_NOT_HUMAN_APPROVAL" ||
      value.status !== "answered" || value.company !== "KEPCO" || value.ktcs_applicable !== false ||
      value.human_approved !== false || value.employee_data_sent !== false ||
      reference?.scope !== "CALCULATION_RULE_REFERENCE_ONLY" || reference.general_rag_eligibility_changed !== false ||
      (reference.topic !== undefined && !night) ||
      !basis || basis.source_mode !== "VERIFIED_CHUNKS" || basis.status !== "VERIFIED" ||
      typeof basis.version !== "string" || !basis.version.length || basis.version.length > 100 ||
      !/^[a-f0-9]{64}$/.test(basis.revision) ||
      typeof basis.application_note !== "string" || !basis.application_note.trim() || basis.application_note.length > 1000 ||
      !Array.isArray(basis.parameters) || basis.parameters.length !== 0 ||
      !Array.isArray(basis.sources) || basis.sources.length !== sourceIds.length ||
      value.sources.length !== 0 || (value.source_conditions?.length ?? 0) !== 0 ||
      (value.condition_review_required?.length ?? 0) !== 0 || !value.paragraphs.length ||
      value.paragraphs.some(paragraph => typeof paragraph.text !== "string" || !paragraph.text.trim() ||
        !Array.isArray(paragraph.citations) || paragraph.citations.length !== 0) ||
      (night ? phases !== "" || value.understanding !== undefined :
        phases !== "question_understanding" || value.understanding?.status !== "ready" ||
        !value.understanding.intents.includes("annual_leave_compensation"))) throw fail();
  const pathFor = (id: string) => "/api/calculators/rule-sources/" + id;
  const hash = async (text: string) => Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text))))
    .map(byte => byte.toString(16).padStart(2, "0")).join("");
  const validSource = async (item: CalculationRuleSource & { human_approved?: boolean; ktcs_applicable?: boolean }, id: string) => !!item && item.id === id &&
    item.origin_type === "CALCULATION_ONLY_LAYOUT_REVIEW" && item.source_url === pathFor(id) &&
    item.human_approved === false && item.ktcs_applicable === false &&
    item.original_url === pathFor(id) + "/original" && typeof item.title === "string" && !!item.title.trim() &&
    typeof item.section === "string" && !!item.section.trim() && typeof item.text === "string" && !!item.text.trim() &&
    /^[a-f0-9]{64}$/.test(item.text_sha256) && /^[a-f0-9]{64}$/.test(item.source_file_sha256) &&
    Array.isArray(item.origin_chunk_ids) && item.origin_chunk_ids.length > 0 &&
    item.origin_chunk_ids.every(id => typeof id === "string" && /^HF-[a-f0-9]+$/.test(id)) &&
    Number.isSafeInteger(item.native_layout?.page) && (item.native_layout?.page ?? 0) > 0 &&
    (await hash(item.text)) === item.text_sha256;
  const valid = await Promise.all(sourceIds.map((id, index) => validSource(basis.sources[index], id)));
  if (valid.some(ok => !ok)) throw fail();
  // Only these fixed local endpoints can verify calculation evidence. The
  // response cannot direct a fetch or add this material to the RAG allowlist.
  const readReference = async <T>(path: string): Promise<T> => {
    const response = await fetch(path, { credentials: "same-origin", cache: "no-store",
      headers: { Accept: "application/json" }, signal: AbortSignal.timeout(15000) });
    if (!response.ok) throw fail();
    const data: unknown = await response.json();
    if (!data || typeof data !== "object") throw fail();
    return data as T;
  };
  const catalog = await readReference<CalculationRuleBasis>(catalogPath);
  if (catalog.status !== "VERIFIED" || catalog.source_mode !== "VERIFIED_CHUNKS" ||
      catalog.version !== basis.version || catalog.revision !== basis.revision || !Array.isArray(catalog.sources)) throw fail();
  const sameSource = (source: CalculationRuleSource, item: CalculationRuleSource | undefined) => !!item &&
    ["id", "title", "section", "text", "text_sha256", "source_file_sha256", "origin_type", "source_url", "original_url"]
      .every(key => item[key as keyof CalculationRuleSource] === source[key as keyof CalculationRuleSource]) &&
    JSON.stringify(item.origin_chunk_ids) === JSON.stringify(source.origin_chunk_ids) &&
    item.native_layout?.page === source.native_layout?.page;
  await Promise.all(sourceIds.map(async (id, index) => {
    const source = basis.sources[index];
    if (!sameSource(source, catalog.sources.find(item => item.id === id))) throw fail();
    const current = await readReference<CalculationRuleSource>(pathFor(id));
    if (!sameSource(source, current) || !(await validSource(current, id))) throw fail();
  }));
}

export async function checkedAnswer(
  value: HrAnswer,
  originalQuestion?: string,
  priorQuestions?: readonly string[],
): Promise<HrAnswer> {
  if (
    !["answered", "needs_review"].includes(value.status) ||
    !Array.isArray(value.paragraphs) ||
    !Array.isArray(value.sources) ||
    !Array.isArray(value.missing_information) ||
    (value.provider_calls !== undefined &&
      (!Array.isArray(value.provider_calls) ||
        value.provider_calls.some(
          (call) => !call || typeof call.phase !== "string",
        )))
  )
    throw new HrError(0, "답변 형식을 확인하지 못해 내용을 표시하지 않았어요.");
  const result: HrAnswer = {
    ...value,
    paragraphs: value.generated_text_withheld ? [] : value.paragraphs,
    source_conditions: value.source_conditions ?? [],
    condition_review_required: value.condition_review_required ?? [],
    partial_verified_text:
      !value.generated_text_withheld && !!value.partial_verified_text,
  };
  const calculationReference = result.answer_method === "VERIFIED_CALCULATION_RULE_REFERENCE";
  const general = result.answer_method === "GENERAL_CONVERSATION";
  const local = result.answer_method === "LOCAL_RESPONSE";
  const cached = result.answer_method === "CACHED_SOURCE_ANSWER";
  if (!cached && (result.cache !== undefined || result.validation === "CACHED_SOURCE_RECHECKED_NO_MODEL_NOT_HUMAN_APPROVAL"))
    throw new HrError(0, "저장 답변의 처리 범위를 확인하지 못했어요.");
  if (!local && (result.local_response !== undefined || result.validation === "LOCAL_RULE_RESPONSE_NO_MODEL"))
    throw new HrError(0, "기본 응답의 처리 범위를 확인하지 못했어요.");
  if (!general && (result.general_response !== undefined || result.validation === "GENERAL_MODEL_RESPONSE_NO_DOCUMENT_SOURCES"))
    throw new HrError(0, "일반 대화와 원문 답변의 처리 범위를 확인하지 못했어요.");
  if (!calculationReference && (result.calculation_reference !== undefined ||
      result.validation === "CALCULATION_RULE_SOURCE_CHECKED_NOT_HUMAN_APPROVAL"))
    throw new HrError(0, "수당 기준 안내의 처리 범위를 확인하지 못했어요.");
  if (result.conversation_id !== undefined || result.conversation_memory !== undefined) {
    const memory = result.conversation_memory;
    const policy = checkedConversationPolicy(memory);
    if (!isConversationId(result.conversation_id) || !memory || policy?.enabled !== true ||
        ![memory.stored_turns, memory.stored_chars, memory.remaining_turns, memory.remaining_chars].every(Number.isSafeInteger) ||
        memory.stored_turns < 0 || memory.stored_turns > memory.max_turns || memory.stored_chars < 0 || memory.stored_chars > memory.max_chars ||
        memory.remaining_turns !== memory.max_turns - memory.stored_turns || memory.remaining_chars !== memory.max_chars - memory.stored_chars ||
        typeof memory.overflow_requires_reset !== "boolean" || typeof memory.current_question_stored !== "boolean" ||
        (priorQuestions !== undefined && memory.stored_turns !== priorQuestions.length + Number(memory.current_question_stored)))
      throw new HrError(0, "대화 기억의 연결을 확인하지 못했어요. 새 대화를 시작해 주세요.");
  }
  const context = result.conversation_context;
  if (context !== undefined && (!context || !["none", "new_topic", "follow_up", "reset_required"].includes(context.status) ||
      !Number.isSafeInteger(context.history_turns) || context.history_turns < 0 || context.history_turns > 32 ||
      (priorQuestions !== undefined && context.history_turns !== priorQuestions.length) ||
      !Array.isArray(context.used_turns) || new Set(context.used_turns).size !== context.used_turns.length ||
      context.used_turns.some(turn => !Number.isSafeInteger(turn) || turn < 1 || turn > context.history_turns) ||
      context.assistant_answers_used !== false || context.history_as_evidence !== false || context.current_question_preserved !== true))
    throw new HrError(0, "이전 질문의 연결을 확인하지 못했어요.");
  if (result.prompt_metadata !== undefined) {
    const metadata = result.prompt_metadata;
    if (!metadata || typeof metadata.version !== "string" || !metadata.prompts ||
        Object.keys(metadata.prompts).sort().join(",") !== "answer,intent,memory,review" ||
        Object.values(metadata.prompts).some(item => !item || !/^[0-9a-f]{64}$/.test(item.sha256)) ||
        (metadata.general_prompt_sha256 !== undefined && !/^[0-9a-f]{64}$/.test(metadata.general_prompt_sha256)))
      throw new HrError(0, "답변 지침 버전을 확인하지 못했어요.");
  }
  if (cached) {
    const info = result.cache;
    if (result.company !== "KEPCO" || result.human_approved !== false || result.ktcs_applicable !== false || result.employee_data_sent !== false ||
        result.status !== "answered" || result.validation !== "CACHED_SOURCE_RECHECKED_NO_MODEL_NOT_HUMAN_APPROVAL" || !info ||
        info.hit !== true || info.version !== "hr-source-answer-cache-20261117-v2" || info.model_api_calls !== 0 || info.source_rechecked !== true ||
        !/^[0-9a-f]{64}$/.test(info.key_sha256) || !/^[0-9a-f]{64}$/.test(info.scope_sha256) ||
        !["curated_alias", "normalized_exact"].includes(info.match) || typeof info.origin_method !== "string" || !info.origin_method ||
        ["LOCAL_RESPONSE","GENERAL_CONVERSATION","VERIFIED_CALCULATION_RULE_REFERENCE","CACHED_SOURCE_ANSWER"].includes(info.origin_method) ||
        !Number.isFinite(info.created_at) || !Number.isFinite(info.expires_at) || info.expires_at <= info.created_at ||
        info.expires_at - info.created_at > 86400 || info.created_at > Date.now()/1000+60 || info.expires_at <= Date.now()/1000 ||
        !Number.isSafeInteger(info.frequency) || info.frequency < 1 ||
        !Array.isArray(result.provider_calls) || result.provider_calls.length !== 0 || result.paragraphs.length < 1 || result.paragraphs.length > 8 ||
        !result.sources.length || result.sources.length > 5 || result.missing_information.length || result.condition_review_required!.length ||
        result.generated_text_withheld || result.partial_verified_text || result.retrieval !== undefined || result.understanding !== undefined ||
        result.calculation_reference !== undefined || result.general_response !== undefined || result.local_response !== undefined ||
        result.conversation_context?.used_turns.length ||
        result.quote_method !== "APPLICATION_RECONSTRUCTED_ORIGINAL_SPANS_NO_GENERATED_QUOTES" ||
        result.sources.some(s => s.company !== "KEPCO" || s.ktcs_applicable !== false || s.human_approved !== false || s.answer_eligible !== true || s.review_only !== false || s.source_mapping_verified !== true))
      throw new HrError(0, "저장 답변의 원문 검증과 유효기간을 확인하지 못했어요.");
  }
  if (local) {
    const info = result.local_response;
    const greetings = ["GREET_HELLO", "GREET_THANKS", "GREET_GOODBYE"];
    const services = ["HELP_CAPABILITIES", "HELP_USAGE"];
    const blocks = ["BLOCK_INVALID_INPUT", "BLOCK_PRIVATE_DATA", "BLOCK_SECRET_REQUEST", "BLOCK_PROMPT_OVERRIDE", "BLOCK_AUTH_BYPASS", "BLOCK_OTHER_EMPLOYEE_DATA", "BLOCK_PROFANITY", "BLOCK_RECORD_FALSIFICATION", "BLOCK_HARMFUL_REQUEST", "BLOCK_SPAM"];
    if (result.company !== "KEPCO" || result.human_approved !== false || result.ktcs_applicable !== false || result.employee_data_sent !== false ||
        result.validation !== "LOCAL_RULE_RESPONSE_NO_MODEL" || !info || info.policy_version !== "hr-chat-preflight-20261123-v3" || info.model_api_calls !== 0 ||
        !(info.kind === "greeting" ? greetings : info.kind === "guardrail" ? blocks : info.kind === "service" ? services : info.kind === "out_of_scope" ? ["SCOPE_OUTSIDE_HR"] : []).includes(info.rule_id) ||
        result.status !== (info.kind === "guardrail" ? "needs_review" : "answered") ||
        result.sources.length !== 0 || result.paragraphs.length !== 1 ||
        result.paragraphs.some(p => !p || typeof p.text !== "string" || !p.text.trim() || p.text.length > 500 || !Array.isArray(p.citations) || p.citations.length !== 0) ||
        !Array.isArray(result.provider_calls) || result.provider_calls.length !== 0 || result.missing_information.length !== 0 ||
        result.source_conditions!.length !== 0 || result.condition_review_required!.length !== 0 ||
        result.retrieval !== undefined || result.understanding !== undefined || result.calculation_reference !== undefined || result.quote_method !== undefined ||
        result.general_response !== undefined || result.prompt_metadata !== undefined || result.conversation_context !== undefined ||
        result.generated_text_withheld === true || result.partial_verified_text === true || result.conversation_memory?.current_question_stored === true ||
        typeof result.notice !== "string" || !result.notice.trim())
      throw new HrError(0, "모델 미호출 응답과 처리 근거를 확인하지 못했어요.");
    return result;
  }
  if (general) {
    const info = result.general_response;
    if (result.company !== "KEPCO" || result.human_approved !== false || result.ktcs_applicable !== false || result.employee_data_sent !== false ||
        result.validation !== "GENERAL_MODEL_RESPONSE_NO_DOCUMENT_SOURCES" || !info ||
        info.basis !== "MODEL_KNOWLEDGE_NO_RETRIEVAL" || info.live_information_verified !== false || info.employee_data_used !== false ||
        !result.prompt_metadata?.general_prompt_sha256 || result.sources.length !== 0 ||
        result.paragraphs.length < 1 || result.paragraphs.length > 4 ||
        result.paragraphs.some(p => typeof p.text !== "string" || !p.text.trim() || p.text.length > 1500 || !Array.isArray(p.citations) || p.citations.length !== 0) ||
        result.missing_information.length > 4 || result.missing_information.some(text => typeof text !== "string" || !text.trim() || text.length > 1500) ||
        (result.status === "needs_review" && !result.missing_information.length) || (result.status === "answered" && result.missing_information.length > 0) ||
        result.provider_calls?.map(call => call.phase).join(",") !== "question_understanding,general_response" ||
        result.source_conditions!.length !== 0 || result.condition_review_required!.length !== 0 ||
        result.retrieval !== undefined || result.understanding !== undefined || result.calculation_reference !== undefined || result.quote_method !== undefined ||
        result.generated_text_withheld === true || result.partial_verified_text === true || result.conversation_memory?.current_question_stored === true ||
        typeof result.notice !== "string" || !result.notice.trim())
      throw new HrError(0, "일반 대화의 답변 유형과 출처 표시를 확인하지 못했어요.");
    return result;
  }
  if (
    result.validation === "NAMED_SOURCE_HELD_NO_SUBSTITUTE_OR_GENERATION" &&
    (result.status !== "needs_review" ||
      value.paragraphs.length !== 0 ||
      result.sources.length !== 0 ||
      !Array.isArray(result.provider_calls) ||
      result.provider_calls.length !== 0 ||
      result.review_search_available !== true ||
      !Array.isArray(result.held_documents) ||
      !result.held_documents.length ||
      result.held_documents.some(
        (name) => typeof name !== "string" || !name.trim(),
      ) ||
      (result.source_conditions?.length ?? 0) !== 0)
  )
    throw new HrError(0, "문서 보류·모델 미호출 상태를 확인하지 못했어요.");
  if (
    result.sources.some(
      (source) =>
        !source ||
        (source as EvidenceSource & { origin_type?: string }).origin_type === "CALCULATION_ONLY_LAYOUT_REVIEW" ||
        source.answer_eligible === false ||
        source.review_only === true ||
        source.used_for_generation === false,
    ) ||
    (result.retrieval?.source_scope === "expanded" &&
      result.sources.some(
        (source) =>
          source.answer_eligible !== true ||
          source.review_only !== false ||
          source.source_mapping_verified !== true,
      ))
  )
    throw new HrError(
      0,
      "검토 전용 자료가 답변 근거에 섞여 있어 표시하지 않았어요.",
    );
  if (result.understanding !== undefined) {
    const understanding = result.understanding;
    const intents = new Set([
      "regular_payday",
      "salary_period",
      "salary_structure",
      "salary_proration",
      "annual_leave_period",
      "annual_leave_entitlement",
      "annual_leave_compensation",
      "sick_leave",
      "leave_permission",
      "childcare_leave",
      "resignation_procedure",
      "retirement_benefit",
      "contract_renewal",
      "work_break",
      "handover",
      "vacancy_fill",
      "recruitment",
      "role_change",
      "position_assignment",
      "work_injury",
      "performance_period",
      "performance_criteria",
      "education_evaluation",
      "education_assignment",
      "welfare",
      "general_hr",
    ]);
    const invalid = () =>
      new HrError(
        0,
        "질문의 의미·조건 분석을 확인하지 못해 답변을 표시하지 않았어요.",
      );
    if (
      !understanding ||
      !["ready", "needs_clarification", "out_of_scope"].includes(
        understanding.status,
      ) ||
      !Array.isArray(understanding.intents) ||
      understanding.intents.length > 3 ||
      understanding.intents.some((intent) => !intents.has(intent)) ||
      new Set(understanding.intents).size !== understanding.intents.length ||
      typeof understanding.interpreted_as !== "string" ||
      understanding.interpreted_as.length > 350 ||
      !["unspecified", "regular", "non_regular", "executive", "mixed"].includes(
        understanding.employment,
      ) ||
      !Array.isArray(understanding.explicit_conditions) ||
      understanding.explicit_conditions.length > 500 ||
      understanding.explicit_conditions.some(
        (condition) =>
          typeof condition !== "string" ||
          !condition.length ||
          condition.length > 500 ||
          (originalQuestion !== undefined &&
            !originalQuestion.includes(condition)),
      ) ||
      typeof understanding.clarification !== "string" ||
      understanding.clarification.length > 180 ||
      understanding.original_question_preserved !== true ||
      understanding.employee_profile_sent === true ||
      understanding.eligibility_decision === true
    )
      throw invalid();
    const inherited = [...(Array.isArray(understanding.context_conditions) ? understanding.context_conditions : []),
      ...(Array.isArray(understanding.context_topics) ? understanding.context_topics : [])];
    if ((understanding.context_conditions !== undefined && !Array.isArray(understanding.context_conditions)) ||
        (understanding.context_topics !== undefined && !Array.isArray(understanding.context_topics)) || inherited.length > 32 ||
        inherited.some(item => !item || item.origin !== "history" || !Number.isSafeInteger(item.turn) ||
          item.turn < 1 || item.turn > (context?.history_turns ?? 0) || typeof item.quote !== "string" ||
          item.quote.length < 1 || item.quote.length > 500 ||
          (priorQuestions !== undefined && !priorQuestions[item.turn - 1]?.includes(item.quote))) ||
        (inherited.length > 0 && understanding.context_used !== true)) throw invalid();
    if (understanding.status === "ready") {
      if (!understanding.intents.length || !understanding.interpreted_as.trim())
        throw invalid();
    } else {
      if (
        understanding.status === "needs_clarification" &&
        !understanding.clarification.trim()
      )
        throw invalid();
      if (
        result.paragraphs.length ||
        result.sources.length ||
        (result.source_conditions?.length ?? 0) ||
        (result.provider_calls?.some(
          (call) => call.phase !== "question_understanding",
        ) ??
          false)
      )
        throw invalid();
      result.status = "needs_review";
    }
    if (result.paragraphs.length) {
      const phases = result.provider_calls?.map((call) => call.phase).join(",");
      const sourceFacts = result.answer_method === "SOURCE_EXTRACTED_FACTS" || calculationReference;
      if (
        sourceFacts
          ? phases !== "question_understanding" ||
            ![
              "SOURCE_EXTRACTED_DAY_AND_EXCEPTION_NOT_HUMAN_APPROVAL",
              "FINAL_DETERMINISTIC_REVALIDATION_NOT_NEW_GENERATION",
              ...(calculationReference ? ["CALCULATION_RULE_SOURCE_CHECKED_NOT_HUMAN_APPROVAL"] : []),
            ].includes(result.validation ?? "")
          : ![
              "question_understanding,draft,source_comparison",
              "question_understanding,draft,draft_recheck,source_comparison",
              "question_understanding,draft,source_comparison,draft_recheck,source_comparison",
            ].includes(phases ?? "")
      )
        throw invalid();
    }
  }
  if (
    !Array.isArray(result.source_conditions) ||
    !Array.isArray(result.condition_review_required) ||
    result.condition_review_required.some((item) => typeof item !== "string")
  )
    throw new HrError(0, "조건 원문 응답을 확인하지 못했어요.");
  if (calculationReference) {
    await checkedCalculationReference(result);
    return result;
  }
  if (
    result.paragraphs.length &&
    ![
      ...(cached ? ["CACHED_SOURCE_RECHECKED_NO_MODEL_NOT_HUMAN_APPROVAL"] : []),
      "AUTOMATIC_ID_QUOTE_NUMBER_CHECKS_NOT_SEMANTIC_APPROVAL",
      "AUTOMATIC_SOURCE_COMPARISON_ID_QUOTE_NUMBER_CHECKS_NOT_HUMAN_APPROVAL",
      "FINAL_DETERMINISTIC_REVALIDATION_NOT_NEW_GENERATION",
    ].includes(value.validation ?? "") &&
    !(
      value.answer_method === "SOURCE_EXTRACTED_FACTS" &&
      value.validation ===
        "SOURCE_EXTRACTED_DAY_AND_EXCEPTION_NOT_HUMAN_APPROVAL"
    )
  )
    throw new HrError(
      0,
      "인용 검사 결과를 확인하지 못해 답변을 표시하지 않았어요.",
    );
  for (const paragraph of result.paragraphs) {
    if (
      typeof paragraph.text !== "string" ||
      !Array.isArray(paragraph.citations) ||
      !paragraph.citations.length
    )
      throw new HrError(0, "문장별 인용이 없는 답변을 표시하지 않았어요.");
    for (const citation of paragraph.citations) {
      const source = value.sources.find((s) => s.id === citation.source_id);
      if (
        !source ||
        typeof source.text !== "string" ||
        typeof citation.quote !== "string" ||
        citation.quote.length < 8 ||
        !source.text.includes(citation.quote)
      )
        throw new HrError(
          0,
          "인용과 원문이 일치하지 않아 답변을 표시하지 않았어요.",
        );
    }
  }
  if (
    result.source_conditions!.length &&
    result.condition_coverage !==
      "CITED_PARAGRAPHS_ONLY_NOT_ALL_REQUIRED_ARTICLES"
  )
    throw new HrError(
      0,
      "조건 원문의 확인 범위를 알 수 없어 답변을 표시하지 않았어요.",
    );
  const hashes = new Map<string, string>();
  const sha256 = async (text: string) =>
    Array.from(
      new Uint8Array(
        await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)),
      ),
    )
      .map((byte) => byte.toString(16).padStart(2, "0"))
      .join("");
  for (const condition of result.source_conditions!) {
    if (!condition || typeof condition !== "object")
      throw new HrError(0, "조건 원문 항목을 확인하지 못했어요.");
    const source = result.sources.find(
      (item) => item.id === condition.source_id,
    );
    const points =
      source && typeof source.text === "string" ? Array.from(source.text) : [];
    if (
      !source ||
      condition.kind !== "ORIGINAL_SOURCE_PARAGRAPH_NOT_GENERATED" ||
      condition.title !== source.title ||
      condition.section !== source.section ||
      condition.human_approved !== false ||
      typeof condition.quote !== "string" ||
      !condition.quote.length ||
      !Number.isInteger(condition.start) ||
      !Number.isInteger(condition.end) ||
      condition.start < 0 ||
      condition.end <= condition.start ||
      condition.end > points.length ||
      points.slice(condition.start, condition.end).join("") !==
        condition.quote ||
      source.sha256 !== condition.source_sha256
    )
      throw new HrError(
        0,
        "조건·예외 원문의 위치나 버전이 일치하지 않아 답변을 표시하지 않았어요.",
      );
    let hash = hashes.get(source.id);
    if (!hash) {
      hash = await sha256(source.text);
      hashes.set(source.id, hash);
    }
    if (
      hash !== condition.source_sha256 ||
      (await sha256(condition.quote)) !== condition.quote_sha256
    )
      throw new HrError(
        0,
        "조건·예외 원문 해시가 일치하지 않아 답변을 표시하지 않았어요.",
      );
  }
  const retrieval = result.retrieval;
  if (result.company === 'USER_UPLOAD' || retrieval?.method === 'uploaded_bge_m3_hybrid') {
    if (result.company !== 'USER_UPLOAD' || result.human_approved !== false || result.ktcs_applicable !== false
        || retrieval?.method !== 'uploaded_bge_m3_hybrid' || retrieval.company !== 'USER_UPLOAD'
        || retrieval.access_scope !== 'SELF' || retrieval.source_scope !== 'uploaded'
        || retrieval.pipeline_version !== 'hr-private-pdf-rag-20261124-v1'
        || !Array.isArray(retrieval.document_ids) || !retrieval.document_ids.length || retrieval.document_ids.length > 3
        || retrieval.document_ids.some(id => !/^[a-f0-9]{32}$/.test(id))
        || new Set(retrieval.document_ids).size !== retrieval.document_ids.length
        || result.sources.some(source => !isUploadedSource(source) || !retrieval.document_ids!.includes(source.uploaded_document_id!))
        || (result.paragraphs.length && result.quote_method !== 'APPLICATION_RECONSTRUCTED_ORIGINAL_SPANS_NO_GENERATED_QUOTES'))
      throw new HrError(0,'업로드 PDF의 검색 범위와 원문 연결을 확인하지 못했어요.');
    for (const source of result.sources) {
      if (await sha256(source.text) !== source.sha256)
        throw new HrError(0,'업로드 PDF의 본문 해시가 일치하지 않아요.');
    }
  }
  if (cached) {
    for (const source of result.sources) {
      if (typeof source.text !== "string" || await sha256(source.text) !== source.sha256)
        throw new HrError(0, "저장 답변의 원문 해시가 일치하지 않아요.");
    }
  }
  if (retrieval?.method === "hr_bge_m3_hybrid") {
    if (
      result.company !== "KEPCO" ||
      result.ktcs_applicable !== false ||
      result.human_approved !== false ||
      result.employee_data_sent !== false ||
      retrieval.company !== "KEPCO" ||
      retrieval.ktcs_applicable !== false ||
      (result.paragraphs.length &&
        result.quote_method !==
          "APPLICATION_RECONSTRUCTED_ORIGINAL_SPANS_NO_GENERATED_QUOTES") ||
      (result.quote_method !== undefined &&
        result.quote_method !==
          "APPLICATION_RECONSTRUCTED_ORIGINAL_SPANS_NO_GENERATED_QUOTES") ||
      new Set(result.sources.map((source) => source.id)).size !==
        result.sources.length
    )
      throw new HrError(
        0,
        "한전 검색 범위와 원문 구간 인용 방식을 확인하지 못해 답변을 표시하지 않았어요.",
      );
    for (const source of result.sources) {
      if (
        source.company !== "KEPCO" ||
        source.ktcs_applicable !== false ||
        typeof source.text !== "string" ||
        (await sha256(source.text)) !== source.sha256
      )
        throw new HrError(
          0,
          "조회된 한전 원문의 회사·본문 해시가 일치하지 않아 답변을 표시하지 않았어요.",
        );
    }
  }
  if (retrieval?.method === "local_bge_m3_dense") {
    const fail = () =>
      new HrError(
        0,
        "질문 임베딩과 실제 검색 청크의 연결을 확인하지 못해 답변을 표시하지 않았어요.",
      );
    if (!Array.isArray(retrieval.matches)) throw fail();
    if (retrieval.status === "OUT_OF_HR_SCOPE") {
      if (
        retrieval.matches.length ||
        retrieval.embedding ||
        result.sources.length ||
        result.paragraphs.length
      )
        throw fail();
    } else {
      const embedding = retrieval.embedding;
      if (
        retrieval.status !== "RETRIEVED" ||
        embedding?.model !== "BAAI/bge-m3" ||
        embedding.dimension !== 1024 ||
        embedding.revision !== "5617a9f61b028005a4858fdac845db406aefb181" ||
        embedding.computed !== true ||
        embedding.cached !== false ||
        embedding.location !== "LOCAL_SERVER" ||
        retrieval.lexical_fallback !== false ||
        retrieval.index?.read_only !== true ||
        !retrieval.matches.length ||
        retrieval.matches.length > 5 ||
        !Array.isArray(retrieval.source_unit_ids) ||
        retrieval.matches.length !== result.sources.length ||
        retrieval.matches.some(
          (chunk) => !chunk || typeof chunk !== "object",
        ) ||
        retrieval.source_unit_ids.length !== result.sources.length ||
        retrieval.source_unit_ids.some(
          (id, index) => id !== result.sources[index]?.id,
        ) ||
        new Set(retrieval.matches.map((c) => c.source_id)).size !==
          retrieval.matches.length
      )
        throw fail();
      for (const [index, chunk] of retrieval.matches.entries()) {
        const source = result.sources.find(
          (item) => item.id === chunk.source_id,
        );
        const points =
          source && typeof source.text === "string"
            ? Array.from(source.text)
            : [];
        if (
          !source ||
          chunk.rank !== index + 1 ||
          typeof chunk.chunk_id !== "string" ||
          !chunk.chunk_id.startsWith("W-") ||
          typeof chunk.text !== "string" ||
          !chunk.text.length ||
          !Number.isInteger(chunk.start) ||
          !Number.isInteger(chunk.end) ||
          chunk.start < 0 ||
          chunk.end <= chunk.start ||
          chunk.end > points.length ||
          points.slice(chunk.start, chunk.end).join("") !== chunk.text ||
          source.sha256 !== chunk.source_sha256 ||
          !Number.isFinite(chunk.similarity) ||
          Math.abs(chunk.similarity) > 1.001
        )
          throw fail();
        let hash = hashes.get(source.id);
        if (!hash) {
          hash = await sha256(source.text);
          hashes.set(source.id, hash);
        }
        if (
          hash !== chunk.source_sha256 ||
          (await sha256(chunk.text)) !== chunk.sha256
        )
          throw fail();
      }
    }
  }
  if (result.partial_verified_text || result.condition_review_required!.length)
    result.status = "needs_review";
  if (result.paragraphs.length && !result.source_conditions!.length) {
    result.status = "needs_review";
    result.condition_review_required = [
      ...result.condition_review_required!,
      "조건·예외 원문 카드가 없어 전체 원문을 직접 확인해야 해요.",
    ];
  }
  return result;
}
