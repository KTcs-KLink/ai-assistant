export const AI = "/api/control/admin/ai";

export const REQUEST_NAMES: Record<string, string> = {
  answer: "규정 답변", guardrail: "사전 검사", router: "업무 분기",
  employee: "본인 조회", calculation: "계산", form: "서식 작성",
  attachment: "첨부 읽기", retrieval: "원문 검색", preview: "초안 확인", submission: "신청 제출",
};

export const STAGE_NAMES: Record<string, string> = {
  intent: "질문 의도와 맥락", planning: "복합 요청 분해", retrieval: "관련 조문 검색",
  question_understanding: "질문 의미 확인",
  evidence_check: "원문 대조", draft: "모델 답변 생성", source_comparison: "답변과 근거 검증",
  draft_recheck: "답변 보완", personal_tool: "개인 업무 실행", employee_db: "본인 자료 조회",
  calculation: "규칙 계산", document_read: "OCR·문서 읽기", form_fill: "서식 항목 채우기",
};

export const VALIDATION_NAMES: Record<string, string> = {
  AUTOMATIC_SOURCE_COMPARISON_ID_QUOTE_NUMBER_CHECKS_NOT_HUMAN_APPROVAL: "답변·인용·수치 자동 검증",
  SOURCE_VERIFIED: "검색 원문 확인",
  NO_SOURCE: "검색 근거 없음",
  NO_APPROVED_SOURCE_NO_GENERATION: "확인된 근거 부족",
};

export const RUN_STATES: Record<string, string> = {
  queued: "대기", running: "실행 중", completed: "완료", partial: "일부 실패",
  failed: "실패", interrupted: "재시작으로 중단", answered: "답변 완료", needs_review: "확인 필요",
  found: "근거 검색 완료", no_sources: "검색 근거 없음", error: "실행 오류",
};

export const MODE_NAMES: Record<string, string> = {
  rag: "규정 RAG", code: "코드 실행", local: "코드 응답", cache: "저장 답변", "db-lookup": "본인 DB",
  unknown: "경로 미확인",
};

export const duration = (ms?: number | null) =>
  ms == null ? "—" : ms < 1000 ? ms.toLocaleString("ko-KR") + " ms" : (ms/1000).toFixed(2) + "초";

export const ratio = (value?: number | null) =>
  value == null ? "—" : (value*100).toLocaleString("ko-KR", { maximumFractionDigits: 1 }) + "%";

export interface Generation {
  phase: string;
  model: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cached_tokens: number | null;
  cost_usd: string | null;
}

export interface Trace {
  id: string;
  at: string;
  kind: string;
  session_tag: string | null;
  status: number;
  elapsed_ms: number;
  mode: string;
  outcome: string | null;
  validation?: string;
  guard_rule?: string;
  answer_method?: string;
  model: string | null;
  model_calls?: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cost_usd: string | null;
  starred: boolean;
  prompt_version?: string;
  prompt_variant?: string;
  source_ids?: string[];
  spans?: { id: number; parent: number | null; stage: string; start_ms: number; duration_ms: number; status: string }[];
  review_state: string | null;
}

export interface Review {
  state: string;
  score: number | null;
  note: string;
  revision: number;
}

export interface Monitor {
  rows: Trace[];
  total: number;
  totals: {
    errors: number; p50_ms: number | null; p95_ms: number | null; model_calls: number;
    unknown_calls: number; known_cost_usd: string; unknown_cost: number; cache_hits: number;
    review_count: number; average_score: number | null;
  };
  daily: { day: string; requests: number; errors: number }[];
  breakdown: { kind: string; count: number }[];
  sessions: { id: string; requests: number; last_at: string; errors: number }[];
  started_at: string | null;
}

export interface PromptVersion {
  id: string;
  name: string;
  tone: string;
  format: string;
  base_version: string;
  created_at: string | null;
  addition?: string;
  sha256?: string;
  compatible?: boolean;
}

export interface Dataset {
  id: string;
  name: string;
  count: number;
  revision: number;
}

export interface Run {
  id: string;
  dataset_id: string;
  dataset_version: number;
  name: string;
  mode: "retrieval" | "answer";
  prompt_id: string;
  state: string;
  total: number;
  completed: number;
  started_at: string;
}

export interface Result {
  question: string;
  answer: string;
  status: string;
  validation?: string;
  elapsed_ms: number;
  sources: { id: string; title: string; section: string }[];
  expected_sources: string[];
  found: string[];
  cited: string[];
  missing_phrases?: string[];
  prompt_id?: string;
  metrics: Record<string, number | boolean | null>;
  usage: Partial<Generation & { call_count: number }>;
}

export interface RunDetail {
  run: Run;
  items: Result[];
  summary: Record<string, { value: number | null; count: number } | string | number>;
}
