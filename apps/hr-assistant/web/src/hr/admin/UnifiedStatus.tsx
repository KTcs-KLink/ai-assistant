import { RefreshCw, ShieldCheck } from "lucide-react";
import { Link } from "react-router-dom";
import { useControl } from "../operations";
import { Loading, PageTitle, QueryError, Stat } from "./ui";
import "./unified-status.css";

type Summary = Record<string, unknown>;
interface UnifiedStatus {
  app: string;
  company: string;
  ktcs_applicable: boolean;
  human_approved: boolean;
  data?: Summary | null;
  golden?: Summary | null;
  preservation?: { status?: string; checked_files?: number | null; changed_files?: number | string[] | null };
  supabase_ingestion: string;
}

function value(summary: Summary | null | undefined, keys: string[]) {
  for (const key of keys) {
    let current: unknown = summary;
    for (const part of key.split(".")) current = current && typeof current === "object" ? (current as Summary)[part] : undefined;
    if (typeof current === "number" && Number.isFinite(current) && current >= 0) return current.toLocaleString("ko-KR");
  }
  return "—";
}

export function AdminUnifiedStatus() {
  const query = useControl<UnifiedStatus>("/api/control/unified-status");
  const data = query.data;
  const identityError = data && data.app !== "KLINK_HR_UNIFIED" ? new Error("통합 인사 서비스의 응답을 확인하지 못했습니다.") : null;
  const preserved = data?.preservation?.status === "PASSED" || data?.preservation?.status === "UNCHANGED";
  const changed = data?.preservation?.changed_files;
  const changedCount = Array.isArray(changed) ? changed.length : typeof changed === "number" && Number.isFinite(changed) && changed >= 0 ? changed : undefined;
  const checked = data?.preservation?.checked_files;
  const checkedCount = typeof checked === "number" && Number.isFinite(checked) && checked >= 0 ? checked : undefined;
  const hold = data?.supabase_ingestion === "HOLD";
  return <>
    <PageTitle eyebrow="DATA & EVALUATION" title="데이터·골든셋 보완" description="통합 앱에 연결한 자료와 보완한 평가 기준, 기존 결과의 보존 상태를 확인하세요.">
      <button className="ops-secondary" onClick={query.refresh}><RefreshCw size={14} />새로고침</button>
    </PageTitle>
    <QueryError error={query.error ?? identityError} retry={query.refresh} />
    {query.loading && !data ? <Loading /> : data && !identityError ? <div className="unified-status-page">
      <div className="unified-status-stats">
        <Stat label="답변용 인사 원문" value={value(data.data, ["active_sources", "counts.active_allowed", "counts.expanded_allowed", "answer_units", "connected_source_units", "answer_source_units", "source_count", "runtime.answer_units"])} note="서버의 현재 보완 결과" />
        <Stat label="골든 질문" value={value(data.golden, ["question_count", "questions", "total_cases", "total", "cases"])} note="원본과 별도 보관한 보완본" />
        <Stat label="기존 파일 보존" value={preserved && changedCount === 0 ? "확인됨" : "확인 필요"} note={checkedCount !== undefined ? `${checkedCount.toLocaleString("ko-KR")}개 파일 대조` : "보존 검사 결과가 아직 없어요"} />
        <Stat label="Supabase 적재" value={hold ? "보류" : "확인 필요"} note="외부 DB 적재를 실행하지 않습니다" />
      </div>
      <div className="unified-status-sections">
        <section><h2>인사 자료 보완</h2><p>추가한 자료와 보류한 자료를 나누어 관리합니다. 검토 자료가 자동으로 답변 근거에 포함되지는 않습니다.</p><dl>
          <div><dt>기존 답변 범위</dt><dd>{value(data.data, ["original_current_sources", "counts.previous_current_allowed", "baseline_answer_units", "baseline_units", "baseline.answer_units"])}</dd></div>
          <div><dt>새로 연결한 원문</dt><dd>{value(data.data, ["newly_connected_to_current", "counts.newly_connected_to_current", "added_answer_units", "new_answer_units", "newly_connected_units", "added_units", "changes.added"])}</dd></div>
          <div><dt>기존 범위에서 제외</dt><dd>{value(data.data, ["removed_from_current", "counts.removed_from_current"])}</dd></div>
          <div><dt>업무 범위 추가 검토</dt><dd>{value(data.data, ["scope_held_candidates", "counts.hr_candidates_not_answer_allowed", "review_required_units", "held_units", "review_only_units", "backlog_units", "pending_units"])}</dd></div>
          <div><dt>원문 구조 추가 검토</dt><dd>{value(data.data, ["original_native_holds", "counts.quarantined_existing_eligible"])}</dd></div>
          <div><dt>새 문서 임베딩</dt><dd>{value(data.data, ["new_document_embeddings", "new_embeddings"])}</dd></div>
        </dl><Link to="/hr/admin/sources">연결된 원문 확인 →</Link></section>
        <section><h2>골든셋 보완</h2><p>질문에 필요한 조건·예외와 원문 근거를 대조한 평가 초안입니다. 자동 검사를 사람의 정답 승인으로 표시하지 않습니다.</p><dl>
          <div><dt>코드 검사를 통과한 초안</dt><dd>{value(data.golden, ["code_checked_draft_ready_cases", "rubric_drafts_code_checked", "changed_cases", "changed_questions", "updated_cases", "revised_cases", "changes.changed_cases"])}</dd></div>
          <div><dt>추가 확인 필요</dt><dd>{value(data.golden, ["review_required_cases", "needs_review_cases", "held_cases", "needs_further_review_cases", "pending_cases"])}</dd></div>
          <div><dt>대조한 근거 구간</dt><dd>{value(data.golden, ["evidence_trace_checked", "source_checks_passed", "source_verified_cases", "verified_cases", "code_checked_cases"])}</dd></div>
        </dl><p className="unified-status-note">질문·답변 의미의 독립 평가와 사람 승인은 별도로 진행해야 합니다.</p></section>
      </div>
      <section className="unified-status-boundary"><ShieldCheck size={22} /><div><h2>보존과 적용 범위</h2><p>기존 원본·벡터·골든셋·평가 결과를 보존하고 보완 자료를 별도로 관리합니다. 현재 자료는 한전 공개 참고자료이며 KTcs 적용과 현행성은 확인 전입니다.</p><dl><div><dt>원천 회사</dt><dd>{data.company === "KEPCO" ? "한국전력" : "확인 필요"}</dd></div><div><dt>기존 파일 변경</dt><dd>{changedCount === undefined ? "미확인" : `${changedCount}개`}</dd></div><div><dt>조직 최종 승인</dt><dd>{data.human_approved === false && data.ktcs_applicable === false ? "확인 전" : "별도 확인 필요"}</dd></div></dl></div></section>
    </div> : null}
  </>;
}
