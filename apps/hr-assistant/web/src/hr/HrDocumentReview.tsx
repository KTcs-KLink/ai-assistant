import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import {
  ArrowRight,
  FileCheck2,
  FileUp,
  RefreshCw,
  Download,
  CheckCircle2,
} from "lucide-react";
import {
  control,
  ControlError,
  useControl,
  dateTime,
  type OpsSession,
} from "./operations";
import "./document-review.css";

const BASE = "/api/control/document-reviews";
const ADMIN = "/api/control/admin/document-reviews";
const STATES: Record<string, string> = {
  draft: "작성 중",
  submitted: "담당자 검토 대기",
  needs_info: "보완 요청",
  resubmitted: "수정본 등록",
  completed: "사전검토 마침",
  cancelled: "검토 취소",
};
const CHECKS: Record<string, string> = {
  identified: "기재내용 찾음",
  not_identified: "기재내용 미확인",
  blank: "빈 항목",
  conflict: "서로 다른 내용",
  unreadable: "판독 확인 필요",
  scope_required: "적용 대상 확인",
  not_applicable: "대상 아님",
};
const EVENTS: Record<string, string> = {
  created: "제출 파일 등록",
  reviewer_created: "담당자 검토 문서 등록",
  submitted: "담당자 검토 요청",
  correction_requested: "보완 요청",
  resubmitted: "수정본 등록·다시 검토",
  completed: "사전검토 마침",
  cancelled: "검토 취소",
};
interface ReviewCase {
  id: string;
  title: string;
  state: string;
  scope: string;
  version: number;
  revision: number;
  updated_at: string;
}
interface Check {
  id: string;
  label: string;
  status: string;
  required: boolean;
  document_quotes: string[];
  basis: { source_id: string; quote: string };
  suggestion: string | null;
}
interface ReviewDetail extends ReviewCase {
  filename: string;
  file_sha256: string;
  result: {
    status: string;
    scope_label: string;
    checks: Check[];
    unresolved: string[];
    manual_checks: string[];
    source: { title: string; section: string; version: string; text: string };
    extraction: {
      pages: number;
      format: string;
      unreadable_pages: number[];
      extraction_complete: boolean;
    };
  };
  versions: {
    version: number;
    filename: string;
    created_at: string;
    file_sha256: string;
  }[];
  events: {
    version: number;
    kind: string;
    actor: string;
    note: string;
    checks: string[];
    created_at: string;
  }[];
}
interface Policy {
  formats: string[];
  max_pages: number;
  boundaries: string[];
}

async function upload(path: string, data: FormData): Promise<ReviewDetail> {
  const response = await fetch(path, {
    method: "POST",
    body: data,
    credentials: "include",
    cache: "no-store",
    signal: AbortSignal.timeout(90000),
  });
  const value = await response.json().catch(() => null);
  if (!response.ok)
    throw new ControlError(
      response.status,
      typeof value?.detail === "string"
        ? value.detail
        : "문서를 등록하지 못했습니다. 파일과 연결 상태를 확인해 주세요.",
    );
  return value as ReviewDetail;
}

export function HrDocumentReview({ admin = false, inChat = false }: { admin?: boolean; inChat?: boolean }) {
  const session = useControl<OpsSession>("/api/control/session", !admin);
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  async function enter() {
    setBusy(true);
    setError("");
    try {
      await control("/api/control/session/demo", "POST", { role: "employee" });
      session.refresh();
    } catch (e) {
      setError(
        e instanceof Error ? e.message : "검토 화면에 접속하지 못했습니다.",
      );
    } finally {
      setBusy(false);
    }
  }
  if (!admin && !session.data)
    return (
      <section className="dr-access">
        <FileCheck2 size={32} />
        <h1>내 서류 제출</h1>
        <p>
          근로계약서를 제출하고 담당자의 검토 상태와 보완 요청을 확인하세요.
        </p>
        <p>
          비식별 문서는 이 PC에 보관하며 외부 AI로 전송하지 않습니다. 현재는
          한전 비정규직 참고 기준의 로컬 체험입니다.
        </p>
        {session.loading ? (
          <p role="status">접속 확인 중…</p>
        ) : (
          <button
            className="ws-primary"
            disabled={busy}
            onClick={() => void enter()}
          >
            서류 제출 시작 <ArrowRight size={16} />
          </button>
        )}
        {error && <p role="alert">{error}</p>}
        {session.error &&
          !(
            session.error instanceof ControlError &&
            session.error.status === 401
          ) && <p role="alert">{session.error.message}</p>}
      </section>
    );
  if (!admin && session.error)
    return (
      <div role="alert">
        {session.error.message}
        <button onClick={session.refresh}>다시 연결</button>
      </div>
    );
  return <ReviewWorkspace admin={admin} inChat={inChat} />;
}

function ReviewWorkspace({ admin, inChat }: { admin: boolean; inChat: boolean }) {
  const base = admin ? ADMIN : BASE;
  const list = useControl<{ items: ReviewCase[] }>(base, true, inChat ? 0 : 30000);
  const policy = useControl<Policy>(base + "/policy");
  const [selected, setSelected] = useState("");
  const detail = useControl<ReviewDetail>(base + "/" + selected, !!selected);
  const [title, setTitle] = useState(""),
    [scope, setScope] = useState("unknown"),
    [file, setFile] = useState<File | null>(null);
  const [replacement, setReplacement] = useState<File | null>(null),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [notice, setNotice] = useState("");
  const [note, setNote] = useState(""),
    [checkIds, setCheckIds] = useState<string[]>([]),
    [originalChecked, setOriginalChecked] = useState(false);
  const item =
    detail.data?.id === selected && !detail.loading && !detail.error
      ? detail.data
      : null;
  useEffect(() => {
    if (!detail.data) return;
    setCheckIds(detail.data.result.unresolved);
    setNote("");
    setOriginalChecked(false);
    setReplacement(null);
  }, [selected, detail.data?.revision]);
  async function action(run: () => Promise<ReviewDetail>, message: string) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const value = await run();
      setSelected(value.id);
      list.refresh();
      detail.refresh();
      setNotice(message);
      setFile(null);
      setReplacement(null);
    } catch (e) {
      setError(e instanceof DOMException && e.name === "TimeoutError"
        ? "검토 요청이 지연되고 있어요. 다시 올리기 전에 문서 목록을 확인해 주세요."
        : e instanceof Error ? e.message : "요청을 완료하지 못했습니다.");
      if (e instanceof DOMException && e.name === "TimeoutError") list.refresh();
      if (e instanceof ControlError && e.status === 409) {
        detail.refresh();
        list.refresh();
      }
    } finally {
      setBusy(false);
    }
  }
  async function register(event: FormEvent) {
    event.preventDefault();
    if (!file) return;
    const body = new FormData();
    body.set("title", title);
    body.set("scope", scope);
    body.set("file", file);
    await action(
      () => upload(base, body),
      admin ? "문서를 등록하고 기재항목을 확인했습니다." : "파일을 등록했습니다. 내용을 확인하고 담당자 검토를 요청하세요.",
    );
  }
  function sample(complete: boolean) {
    const text = [
      "가상 근로계약서 예제 · 실제 계약이 아닙니다.",
      "계약기간: 2026-12-01 ~ 2027-11-30",
      "근로시간: 09:00 ~ 18:00, 1일 8시간",
      "휴게시간: 12:00 ~ 13:00",
      "임금 구성항목: 기본급 2500000원, 고정수당 100000원",
      "임금 계산항목: 월 지급액은 기본급과 고정수당의 합계",
      "임금 지급방법: 매월 25일 본인 명의 계좌 지급",
      "휴일: 매주 일요일 및 지정 휴일",
      complete ? "휴가: 연차유급휴가 등 회사 규정에 따름" : "휴가:",
      "근무장소: 가상 사업소",
      complete ? "담당업무: 사무 보조" : "담당업무:",
    ].join("\n");
    setFile(
      new File(
        [text],
        complete ? "가상계약서_기재완료.txt" : "가상계약서_보완필요.txt",
        { type: "text/plain" },
      ),
    );
    setTitle(complete ? "가상 계약서 기재 확인" : "가상 계약서 보완 검토");
    setScope("non_regular");
  }
  const decision = (suffix: string, body: unknown) =>
    control<ReviewDetail>(base + "/" + selected + suffix, "POST", body);
  const latestCorrection = item?.events
    .filter(
      (e) => e.kind === "correction_requested" && e.version === item.version,
    )
    .at(-1);
  const canReplace = item?.state !== "cancelled" && (!admin ||
    item?.events.some(event => event.kind === "reviewer_created"));
  return (
    <div className={inChat ? "dr-page dr-chat" : "dr-page"}>
      {!inChat && <header className="dr-header">
        <div>
          <p className="dr-kicker">DOCUMENT REVIEW</p>
          <h1>{admin ? "서류 사전검토" : "내 서류 제출"}</h1>
          <p>
            {admin
              ? "계약서 기재항목을 검토하고 필요한 보완을 요청하세요."
              : "근로계약서를 제출하고 담당자의 검토 결과와 보완 요청을 확인하세요."}
          </p>
        </div>
        <button
          className="ws-secondary"
          onClick={() => {
            list.refresh();
            detail.refresh();
          }}
          disabled={busy}
        >
          <RefreshCw size={16} />
          새로고침
        </button>
      </header>}
      <p className="dr-boundary">
        한전 비정규직 참고 기준 · 회사 공식 접수·결재는 연결 전 · 파일은 이 PC에
        보관하며 외부 AI로 전송하지 않습니다.
      </p>
      {!inChat && <div className="dr-links">
        <Link to="/hr/assistant">규정 질문으로 돌아가기</Link>
        {!admin && <Link to="/hr/inbox">내 할 일 확인</Link>}
      </div>}
      {error && (
        <p className="dr-error" role="alert">
          {error}
        </p>
      )}
      {notice && (
        <p className="dr-success" role="status">
          {notice}
        </p>
      )}
      <div className="dr-layout">
        <aside className="dr-side">
            <form
              className="dr-card dr-upload"
              onSubmit={(e) => void register(e)}
            >
              <h2>
                <FileUp size={19} />{admin ? "새 문서 검토" : "제출할 파일 등록"}
              </h2>
              <label>
                {admin ? "검토 제목" : "서류 제목"}
                <input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  required
                  minLength={2}
                  maxLength={100}
                  disabled={busy}
                />
              </label>
              <label>
                적용 대상
                <select
                  value={scope}
                  onChange={(e) => setScope(e.target.value)}
                  disabled={busy}
                >
                  <option value="unknown">적용 대상 미확인</option>
                  <option value="non_regular">비정규직</option>
                  <option value="part_time">단시간 비정규직</option>
                </select>
              </label>
              <label>
                계약서 파일
                <input
                  key={file?.name ?? "new"}
                  type="file"
                  accept=".pdf,.docx,.txt,.json"
                  onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                  disabled={busy}
                />
              </label>
              {file && <p className="dr-filename">선택: {file.name}</p>}
              <small>
                PDF·DOCX·UTF-8 TXT·JSON / 5MB 이하. PDF는 20쪽 이하.
                스캔·서명·첨부 진위는 별도 확인합니다.
              </small>
              {admin && <div className="dr-examples">
                <button
                  type="button"
                  onClick={() => sample(false)}
                  disabled={busy}
                >
                  보완 필요 예제
                </button>
                <button
                  type="button"
                  onClick={() => sample(true)}
                  disabled={busy}
                >
                  기재 완료 예제
                </button>
              </div>}
              <button
                className="ws-primary"
                type="submit"
                disabled={
                  busy || !file || title.trim().length < 2 || !policy.data || !!policy.error
                }
              >
                {busy ? "처리 중…" : policy.loading ? "검토 기준 확인 중…" : admin ? "등록하고 사전검토" : "파일 등록"}
              </button>
              {policy.error && <p role="alert">{policy.error.message}</p>}
            </form>
          <section className="dr-card">
            <h2>{admin ? "검토 문서" : "내 제출 서류"}</h2>
            {list.loading && <p role="status">문서 목록 확인 중…</p>}
            {list.error && <p role="alert">{list.error.message}</p>}
            {list.data?.items.length === 0 && (
              <p>아직 등록된 문서가 없습니다.</p>
            )}
            <div className="dr-case-list">
              {list.data?.items.map((row) => (
                <button
                  key={row.id}
                  className={selected === row.id ? "selected" : ""}
                  onClick={() => {
                    setSelected(row.id);
                    setError("");
                    setNotice("");
                  }}
                  disabled={busy}
                  aria-pressed={selected === row.id}
                >
                  <strong>{row.title}</strong>
                  <span>
                    {STATES[row.state]} · v{row.version}
                  </span>
                  <small>{dateTime(row.updated_at)}</small>
                </button>
              ))}
            </div>
          </section>
        </aside>
        <section className="dr-main" aria-busy={busy || detail.loading}>
          {!selected && !inChat && (
            <div className="dr-card dr-empty">
              <FileCheck2 size={36} />
              <h2>{admin ? "문서를 선택하면 검토 결과가 표시됩니다." : "문서를 선택해 제출 상태를 확인하세요."}</h2>
              {admin && <p>
                찾은 내용과 확인이 필요한 항목을 구분합니다. 기재내용이 있어도
                계약의 적법성·서명·진위를 보증하지 않습니다.
              </p>}
            </div>
          )}
          {selected && detail.loading && (
            <p role="status">검토 결과를 확인하고 있습니다.</p>
          )}
          {detail.error && <p role="alert">{detail.error.message}</p>}
          {item && (
            <>
              <section className="dr-card">
                <div className="dr-detail-heading">
                  <div>
                    <h2>{item.title}</h2>
                    <p>
                      {item.result.scope_label} · {item.filename} · 현재 v
                      {item.version}
                    </p>
                  </div>
                  <span className={"dr-state " + item.state}>
                    {STATES[item.state]}
                  </span>
                </div>
                {admin && <div className="dr-result">
                  <strong>
                    {item.state === "completed"
                      ? "기재항목 식별 완료 · 담당자 검토 기록 있음"
                      : item.result.status === "ready_for_reviewer"
                      ? "기재항목 식별 완료 · 담당자 확인 필요"
                      : "확인이 필요한 항목이 있습니다"}
                  </strong>
                  <span>
                    {
                      item.result.checks.filter(
                        (c) => c.status === "identified",
                      ).length
                    }
                    개 식별 / {item.result.unresolved.length}개 추가 확인
                  </span>
                </div>}
                {!!item.result.extraction.unreadable_pages.length && (
                  <p className="dr-error">
                    {item.result.extraction.unreadable_pages.join(", ")}쪽의
                    본문을 읽지 못했습니다. 이 부분을 누락으로 판정하지
                    않았습니다. 텍스트가 포함된 문서나 판독 가능한 수정본을 올려
                    주세요.
                  </p>
                )}
                {item.scope === "unknown" && (
                  <p className="dr-error">
                    적용 대상이 미확인입니다. 비정규직·단시간 여부가 확인된
                    건으로 새 검토를 시작해 주세요.
                  </p>
                )}
                {item.state === "needs_info" && latestCorrection && (
                  <div className="dr-correction">
                    <h3>담당자의 보완 요청 · v{latestCorrection.version}</h3>
                    <p>{latestCorrection.note}</p>
                    {latestCorrection.checks.length > 0 && (
                      <ul>
                        {item.result.checks
                          .filter((c) => latestCorrection.checks.includes(c.id))
                          .map((c) => (
                            <li key={c.id}>{c.label}</li>
                          ))}
                      </ul>
                    )}
                    <small>
                      {dateTime(latestCorrection.created_at)} ·{" "}
                      {latestCorrection.actor}
                    </small>
                  </div>
                )}
                {admin && <>
                <div className="dr-table-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>기재항목</th>
                        <th>검토 결과</th>
                        <th>문서에서 찾은 내용·확인 사항</th>
                      </tr>
                    </thead>
                    <tbody>
                      {item.result.checks.map((check) => (
                        <tr key={check.id}>
                          <td>{check.label}</td>
                          <td>
                            <span className={"dr-check " + check.status}>
                              {CHECKS[check.status]}
                            </span>
                          </td>
                          <td>
                            {check.document_quotes.map((q, i) => (
                              <blockquote key={i}>{q}</blockquote>
                            ))}
                            {check.suggestion && <p>{check.suggestion}</p>}
                            <details>
                              <summary>한전 원문 근거</summary>
                              <blockquote>{check.basis.quote}</blockquote>
                              <small>
                                {item.result.source.title} ·{" "}
                                {item.result.source.section}
                              </small>
                            </details>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <details className="dr-reference">
                  <summary>검토 기준 원문·범위 보기</summary>
                  <h3>
                    {item.result.source.title} · {item.result.source.section}
                  </h3>
                  <p>{item.result.source.text}</p>
                  <small>보존된 자료 버전: {item.result.source.version}</small>
                  <p>
                    한전 비정규직 기재사항을 참고한 항목 검사입니다.
                    정규직·KTcs의 전체 계약 요건으로 확대 적용하지 않습니다.
                  </p>
                </details>
                <div className="dr-manual">
                  <h3>담당자가 별도로 확인할 내용</h3>
                  <ul>
                    {item.result.manual_checks.map((x) => (
                      <li key={x}>{x}</li>
                    ))}
                  </ul>
                </div>
                </>}
                <div className="dr-actions">
                  <a
                    className="ws-secondary"
                    href={base + "/" + item.id + "/file"}
                  >
                    <Download size={16} />
                    현재 원본 다운로드
                  </a>
                  {!admin && ["draft", "resubmitted"].includes(item.state) && (
                    <button
                      className="ws-primary"
                      disabled={busy}
                      onClick={() =>
                        void action(
                          () =>
                            decision("/submit", { revision: item.revision }),
                          "담당자 검토함에 요청을 등록했습니다.",
                        )
                      }
                    >
                      담당자 검토 요청 <ArrowRight size={16} />
                    </button>
                  )}
                  {!admin && item.state !== "cancelled" && (
                    <button
                      className="ws-secondary"
                      disabled={busy}
                      onClick={() =>
                        void action(
                          () =>
                            decision("/cancel", { revision: item.revision }),
                          "검토 요청을 취소했습니다.",
                        )
                      }
                    >
                      검토 취소
                    </button>
                  )}
                </div>
              </section>
              {canReplace && (
                <form
                  className="dr-card dr-resubmit"
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (!replacement) return;
                    const data = new FormData();
                    data.set("revision", String(item.revision));
                    data.set("file", replacement);
                    void action(
                      () => upload(base + "/" + item.id + "/resubmit", data),
                      "수정본을 등록했습니다. 이전 버전의 검토 판정은 새 버전에 적용하지 않습니다.",
                    );
                  }}
                >
                  <h2>수정본 등록</h2>
                  <p>{admin ? "수정본의 기재항목을 새 버전으로 검토합니다." : "수정본을 등록한 뒤 담당자 검토를 다시 요청할 수 있습니다."}</p>
                  <label>
                    수정한 파일
                    <input
                      key={item.version}
                      type="file"
                      accept=".pdf,.docx,.txt,.json"
                      required
                      onChange={(e) =>
                        setReplacement(e.target.files?.[0] ?? null)
                      }
                      disabled={busy}
                    />
                  </label>
                  <button
                    className="ws-primary"
                    disabled={busy || !replacement}
                    type="submit"
                  >
                    {admin ? "수정본으로 다시 검토" : "수정본 등록"}
                  </button>
                </form>
              )}
              {admin && item.state === "submitted" && (
                <section className="dr-card dr-reviewer">
                  <h2>담당자 검토</h2>
                  <p>현재 v{item.version}에 대한 요청으로 기록됩니다.</p>
                  <fieldset>
                    <legend>보완할 항목</legend>
                    <div className="dr-checkboxes">
                      {item.result.checks
                        .filter((c) => c.status !== "not_applicable")
                        .map((c) => (
                          <label key={c.id}>
                            <input
                              type="checkbox"
                              checked={checkIds.includes(c.id)}
                              onChange={(e) =>
                                setCheckIds((prev) =>
                                  e.target.checked
                                    ? [...prev, c.id]
                                    : prev.filter((id) => id !== c.id),
                                )
                              }
                              disabled={busy}
                            />
                            {c.label}
                          </label>
                        ))}
                    </div>
                  </fieldset>
                  <label>
                    검토 내용·보완 요청
                    <textarea
                      value={note}
                      onChange={(e) => setNote(e.target.value)}
                      maxLength={1500}
                      minLength={5}
                      rows={5}
                      disabled={busy}
                      placeholder="수정할 항목과 이유를 적어 주세요."
                    />
                  </label>
                  <label className="dr-confirm">
                    <input
                      type="checkbox"
                      checked={originalChecked}
                      onChange={(e) => setOriginalChecked(e.target.checked)}
                      disabled={busy}
                    />
                    원본과 적용 조건을 확인했습니다.
                  </label>
                  <div className="dr-actions">
                    <button
                      className="ws-primary"
                      disabled={busy || note.trim().length < 5}
                      onClick={() =>
                        void action(
                          () =>
                            decision("/request-correction", {
                              revision: item.revision,
                              note,
                              checks: checkIds,
                            }),
                          "직원의 검토 화면과 내 할 일에 보완 요청을 등록했습니다.",
                        )
                      }
                    >
                      보완 요청 등록
                    </button>
                    <button
                      className="ws-secondary"
                      disabled={
                        busy ||
                        !originalChecked ||
                        note.trim().length < 5 ||
                        item.result.status !== "ready_for_reviewer"
                      }
                      onClick={() =>
                        void action(
                          () =>
                            decision("/complete", {
                              revision: item.revision,
                              note,
                              original_checked: originalChecked,
                            }),
                          "사전검토를 마쳤습니다. 회사 결재·계약 승인은 별도입니다.",
                        )
                      }
                    >
                      <CheckCircle2 size={16} />
                      사전검토 마침
                    </button>
                  </div>
                </section>
              )}
              <section className="dr-card">
                <h2>문서 버전·처리 이력</h2>
                <p>
                  이전 버전의 검토 기록은 이력으로 남습니다. 현재 파일의
                  승인으로 이어받지 않습니다.
                </p>
                <ol className="dr-history">
                  {[...item.events].reverse().map((event, i) => (
                    <li key={i}>
                      <strong>
                        {EVENTS[event.kind] ?? event.kind} · v{event.version}
                      </strong>
                      <small>
                        {dateTime(event.created_at)} · {event.actor}
                      </small>
                      {event.note && <p>{event.note}</p>}
                    </li>
                  ))}
                </ol>
                <details>
                  <summary>보관된 파일 버전</summary>
                  {item.versions.map((v) => (
                    <p key={v.version}>
                      <a
                        href={
                          base + "/" + item.id + "/file?version=" + v.version
                        }
                      >
                        v{v.version} · {v.filename}
                      </a>
                      <small> · {dateTime(v.created_at)}</small>
                    </p>
                  ))}
                </details>
              </section>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
