import { useState, type FormEvent } from "react";
import { ArrowDownToLine, ChevronLeft, ChevronRight, Clock3, GitBranch, ListFilter, RefreshCw, Star } from "lucide-react";
import { useSearchParams } from "react-router-dom";
import { WorkspaceDialog } from "../HrWorkspaceShell";
import { control, count, dateTime, money, useControl } from "../operations";
import { AI, duration, MODE_NAMES, ratio, REQUEST_NAMES, STAGE_NAMES, VALIDATION_NAMES, type Generation, type Monitor, type Review, type Trace } from "./aiOps";
import { Badge, Empty, Loading, PageTitle, QueryError, Stat } from "./ui";

function stateLabel(row: Trace) {
  if (row.status >= 400) return "오류 " + row.status;
  if (row.outcome === "needs_review" || row.outcome === "clarification") return "확인 필요";
  if (row.outcome === "continue") return "다음 단계로";
  return "완료";
}

function TraceDetail({ id, close, refresh }: { id: string; close: () => void; refresh: () => void }) {
  const path = AI + "/traces/" + id;
  const detail = useControl<{ trace: Trace; generations: Generation[]; review: Review | null }>(path);
  const [score, setScore] = useState(3);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const trace = detail.data?.trace;
  const review = detail.data?.review;
  const validation = trace?.validation ?? trace?.guard_rule;

  async function change(target: string, method: string, body: object) {
    setBusy(true);
    setError("");
    try {
      await control(path + target, method, body);
      detail.refresh();
      refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "변경을 저장하지 못했어요.");
    } finally {
      setBusy(false);
    }
  }
  function submit(event: FormEvent) {
    event.preventDefault();
    if (review) void change("/review", "PATCH", { score, note, revision: review.revision });
  }

  return <WorkspaceDialog title="요청 상세" close={close}>
    <div className="ai-trace-detail">
      <QueryError error={detail.error} retry={detail.refresh} />
      {!trace && detail.loading && <Loading />}
      {trace && <>
        <div className="ai-inline">
          <h3>{REQUEST_NAMES[trace.kind] ?? trace.kind}</h3>
          <Badge state={trace.status >= 400 ? "failed" : "completed"}>{stateLabel(trace)}</Badge>
          <button className="ops-secondary" aria-pressed={Boolean(trace.starred)} disabled={busy}
            onClick={() => void change("/star", "PATCH", { starred: !trace.starred })}>
            <Star size={14} fill={trace.starred ? "currentColor" : "none"} /> 관심 기록
          </button>
        </div>
        <p className="ai-id">{trace.id} · {dateTime(trace.at)} · {trace.session_tag ?? "세션 확인 없음"}</p>
        <dl className="ai-detail-grid">
          <div><dt>실행 경로</dt><dd>{MODE_NAMES[trace.mode] ?? trace.mode}</dd></div>
          <div><dt>전체 소요</dt><dd>{duration(trace.elapsed_ms)}</dd></div>
          <div><dt>모델 호출</dt><dd>{trace.model_calls == null ? "미확인" : count(trace.model_calls) + "회"}</dd></div>
          <div><dt>추정 비용</dt><dd>{trace.model_calls === 0 ? money(0) : money(trace.cost_usd)}</dd></div>
          <div><dt>입력 / 출력 토큰</dt><dd>{trace.model_calls === 0 ? "0 / 0" : count(trace.input_tokens) + " / " + count(trace.output_tokens)}</dd></div>
          <div><dt>프롬프트</dt><dd>{trace.prompt_variant ?? trace.prompt_version ?? "—"}</dd></div>
        </dl>
        {validation && <p className="ai-muted" title={validation}>검증 결과 · {VALIDATION_NAMES[validation] ?? validation}</p>}
        <h3>실행 단계</h3>
        {trace.spans?.length ? <ol className="ai-spans">
          {trace.spans.map((span) => <li key={span.id} data-child={span.parent != null}>
            <div><span>{STAGE_NAMES[span.stage] ?? span.stage}</span><b>{duration(span.duration_ms)}</b></div>
            <div className="ai-span-track" title={duration(span.start_ms) + "에 시작"}>
              <i className={span.status === "error" ? "error" : ""} style={{
                left: Math.min(99, span.start_ms/Math.max(1, trace.elapsed_ms)*100) + "%",
                width: Math.max(1, Math.min(100, span.duration_ms/Math.max(1, trace.elapsed_ms)*100)) + "%",
              }} />
            </div>
          </li>)}
        </ol> : <p className="ai-muted">이 요청에는 전체 소요 시간만 기록됐어요.</p>}
        {!!detail.data?.generations.length && <>
          <h3>모델 호출과 사용량</h3>
          <div className="ai-table-scroll"><table className="ai-table">
            <thead><tr><th>단계</th><th>모델</th><th>입력</th><th>출력</th><th>추정 비용</th></tr></thead>
            <tbody>{detail.data.generations.map((call, index) => <tr key={index}>
              <td>{STAGE_NAMES[call.phase] ?? call.phase}</td><td>{call.model ?? "—"}</td>
              <td>{count(call.input_tokens)}</td><td>{count(call.output_tokens)}</td><td>{money(call.cost_usd)}</td>
            </tr>)}</tbody>
          </table></div>
        </>}
        {!!trace.source_ids?.length && <details><summary>검색에 사용한 원문 ID</summary><p className="ai-id">{trace.source_ids.join(" · ")}</p></details>}
        <h3>사람 검토</h3>
        {!review ? <button className="ops-secondary" disabled={busy} onClick={() => void change("/review", "POST", {})}>검토 대기에 추가</button>
          : review.state === "scored" ? <p>기록된 점수 <strong>{review.score} / 5</strong>{review.note && <span> · {review.note}</span>}</p>
          : <form className="ai-review-form" onSubmit={submit}>
            <label>검토 점수<select value={score} onChange={event => setScore(Number(event.target.value))}>
              {[1, 2, 3, 4, 5].map(value => <option key={value} value={value}>{value}점</option>)}
            </select></label>
            <label>검토 메모<input value={note} maxLength={600} onChange={event => setNote(event.target.value)} /></label>
            <button className="ops-primary" disabled={busy}>점수 저장</button>
          </form>}
        {error && <p className="ops-error" role="alert">{error}</p>}
      </>}
    </div>
  </WorkspaceDialog>;
}

export function AdminMonitoring() {
  const [days, setDays] = useState(7);
  const [kind, setKind] = useState("");
  const [status, setStatus] = useState("");
  const [session, setSession] = useState("");
  const [starred, setStarred] = useState(false);
  const [offset, setOffset] = useState(0);
  const [location, setLocation] = useSearchParams();
  const [queue, setQueue] = useState(false);
  const traceId = location.get("trace") ?? "";
  const trace = /^TRC-[a-f0-9]{12}$/.test(traceId) ? traceId : "";
  const params = new URLSearchParams({ days: String(days), kind, status, session, starred: String(starred), offset: String(offset) });
  const query = useControl<Monitor>(AI + "/monitor?" + params, true, 20000);
  const reviews = useControl<{ items: (Review & { trace_id: string; kind: string; updated_at: string })[] }>(AI + "/reviews", queue);
  const data = query.data;
  const totals = data?.totals;
  const maxDaily = Math.max(1, ...(data?.daily.map(row => row.requests) ?? []));
  function refresh() {
    query.refresh();
    if (queue) reviews.refresh();
  }
  function setTrace(id: string) {
    const next = new URLSearchParams(location);
    if (id) next.set("trace", id);
    else next.delete("trace");
    setLocation(next, { replace: true });
  }

  return <>
    <PageTitle eyebrow="AI 운영" title="요청 추적" description="실제 채팅과 업무 도구의 실행 단계, 시간, 사용량을 확인합니다.">
      <select aria-label="요청 조회 기간" value={days} onChange={event => { setDays(Number(event.target.value)); setOffset(0); }}>
        {[1, 7, 30, 90].map(value => <option key={value} value={value}>최근 {value}일</option>)}
      </select>
      <button className="ops-secondary" onClick={refresh}><RefreshCw size={14} />새로고침</button>
      <a className="ops-secondary" href={AI + "/traces/export?days=" + days} download><ArrowDownToLine size={14} />기간 CSV</a>
    </PageTitle>
    <QueryError error={query.error} retry={query.refresh} />
    <div className="ops-stats">
      <Stat label="추적 요청" value={count(data?.total)} note={"저장 답변 " + count(totals?.cache_hits) + "건"}><GitBranch size={17} /></Stat>
      <Stat label="HTTP 오류율" value={data?.total && totals ? ratio(totals.errors/data.total) : "—"} note={"오류 " + count(totals?.errors) + "건"} />
      <Stat label="p95 소요 시간" value={duration(totals?.p95_ms)} note={"중앙값 " + duration(totals?.p50_ms)}><Clock3 size={17} /></Stat>
      <Stat label="추정 비용" value={money(totals?.known_cost_usd)} note={"미산정 " + count(totals?.unknown_cost) + "건"} />
    </div>
    <div className="ai-overview-grid">
      <section className="ops-panel ai-volume">
        <header><div><h2>처리 추이</h2><p>{data?.started_at ? dateTime(data.started_at) + " 기록 시작" : "채팅 요청이 들어오면 기록됩니다."}</p></div></header>
        <div className="ai-volume-chart" aria-label="일자별 요청 및 오류">
          {data?.daily.map((row, index) => <div key={row.day} title={row.day + " · 요청 " + row.requests + "건 · 오류 " + row.errors + "건"}>
            <span><i style={{ height: row.requests/maxDaily*100 + "%" }}><b style={{ height: (row.requests ? row.errors/row.requests*100 : 0) + "%" }} /></i></span>
            <small>{index % Math.ceil(days/7) === 0 ? row.day.slice(5) : ""}</small>
          </div>)}
        </div>
        <div className="ai-chart-caption"><i />요청 수 <i />HTTP 오류</div>
      </section>
      <section className="ops-panel">
        <header><div><h2>실행 경로</h2><p>요청 종류별 건수</p></div></header>
        <ul className="ai-route-breakdown">
          {data?.breakdown.map(row => <li key={row.kind}><button type="button" onClick={() => { setKind(row.kind); setOffset(0); }}>
            {REQUEST_NAMES[row.kind] ?? row.kind}<b>{count(row.count)}건</b>
          </button></li>)}
        </ul>
        {!data?.breakdown.length && <p className="ai-muted ai-pad">집계된 경로가 없습니다.</p>}
      </section>
    </div>
    <section className="ops-panel">
      <header className="ai-wrap">
        <div><h2>{queue ? "사람 검토" : "요청 기록"}</h2><p>업무 단계와 상태를 기록합니다. 질문·답변 원문과 직원 DB 값은 기록에 포함되지 않습니다.</p></div>
        <div className="ops-segment">
          <button aria-pressed={!queue} onClick={() => setQueue(false)}>요청 기록</button>
          <button aria-pressed={queue} onClick={() => setQueue(true)}>사람 검토</button>
        </div>
      </header>
      {queue ? <>
        <QueryError error={reviews.error} retry={reviews.refresh} />
        {reviews.loading && !reviews.data && <Loading />}
        {reviews.data?.items.length ? <div className="ai-table-scroll"><table className="ai-table">
          <thead><tr><th>요청</th><th>유형</th><th>상태</th><th>점수</th><th>갱신</th></tr></thead>
          <tbody>{reviews.data.items.map(row => <tr key={row.trace_id}>
            <td><button className="ai-text-button" onClick={() => setTrace(row.trace_id)}>{row.trace_id}</button></td>
            <td>{REQUEST_NAMES[row.kind]}</td><td>{row.state === "open" ? "대기" : "검토 완료"}</td>
            <td>{count(row.score)}</td><td>{dateTime(row.updated_at)}</td>
          </tr>)}</tbody>
        </table></div> : !reviews.loading && <Empty title="검토 대기 기록이 없습니다" description="요청 상세에서 검토 대기에 추가할 수 있습니다." />}
      </> : <>
        <div className="ai-filters">
          <ListFilter size={17} />
          <select aria-label="요청 유형" value={kind} onChange={event => { setKind(event.target.value); setOffset(0); }}>
            <option value="">모든 유형</option>
            {Object.entries(REQUEST_NAMES).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
          <select aria-label="요청 상태" value={status} onChange={event => { setStatus(event.target.value); setOffset(0); }}>
            <option value="">모든 상태</option><option value="success">완료</option><option value="held">확인 필요</option><option value="error">HTTP 오류</option>
          </select>
          <select aria-label="익명 세션" value={session} onChange={event => { setSession(event.target.value); setOffset(0); }}>
            <option value="">모든 접속 세션</option>
            {data?.sessions.map(row => <option key={row.id} value={row.id}>{row.id} · {row.requests}건</option>)}
          </select>
          <label><input type="checkbox" checked={starred} onChange={event => { setStarred(event.target.checked); setOffset(0); }} />관심 기록만</label>
        </div>
        {query.loading && !data ? <Loading /> : data?.rows.length ? <>
          <div className="ai-table-scroll"><table className="ai-table">
            <thead><tr><th>시간</th><th>요청과 경로</th><th>상태</th><th>소요</th><th>모델 호출</th><th>추정 비용</th></tr></thead>
            <tbody>{data.rows.map(row => <tr key={row.id}>
              <td>{dateTime(row.at)}</td><td><button className="ai-text-button" onClick={() => setTrace(row.id)}>
                {row.starred ? "★ " : ""}{REQUEST_NAMES[row.kind] ?? row.kind}
              </button><small>{row.id} · {MODE_NAMES[row.mode] ?? row.mode}</small></td>
              <td><Badge state={row.status >= 400 ? "failed" : "completed"}>{stateLabel(row)}</Badge></td>
              <td>{duration(row.elapsed_ms)}</td><td>{count(row.model_calls)}</td>
              <td>{row.model_calls === 0 ? money(0) : money(row.cost_usd)}</td>
            </tr>)}</tbody>
          </table></div>
          <div className="ai-pagination">
            <span>{count(offset+1)}–{count(Math.min(data.total, offset+40))} / {count(data.total)}건</span>
            <button className="ops-secondary" aria-label="이전 페이지" disabled={!offset} onClick={() => setOffset(offset-40)}><ChevronLeft size={15} /></button>
            <button className="ops-secondary" aria-label="다음 페이지" disabled={offset+40 >= data.total} onClick={() => setOffset(offset+40)}><ChevronRight size={15} /></button>
          </div>
        </> : <Empty title="조건에 맞는 요청이 없습니다" description="조회 조건을 바꾸거나 AI 업무 도우미에서 질문해 보세요." to="/hr/assistant" action="AI 업무 도우미" />}
      </>}
    </section>
    {trace && <TraceDetail key={trace} id={trace} refresh={refresh} close={() => setTrace("")} />}
  </>;
}
