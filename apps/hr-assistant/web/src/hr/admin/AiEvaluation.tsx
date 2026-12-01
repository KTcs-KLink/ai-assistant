import { useState, type FormEvent } from "react";
import { ArrowDownToLine, FlaskConical, Plus, RefreshCw } from "lucide-react";
import { useSearchParams } from "react-router-dom";
import { WorkspaceDialog } from "../HrWorkspaceShell";
import { control, count, dateTime, money, useControl } from "../operations";
import { useAdmin } from "./context";
import { AI, duration, ratio, RUN_STATES, VALIDATION_NAMES, type Dataset, type PromptVersion, type Result, type Run, type RunDetail } from "./aiOps";
import { Badge, Empty, Loading, PageTitle, QueryError, Stat } from "./ui";

interface DatasetItem {
  id: string;
  question: string;
  source_ids: string[];
  phrases: string[];
  expectation: string;
}

const SEARCH_METRICS = [
  ["precision_at_5", "Precision@5"],
  ["recall_at_5", "Recall@5"],
];
const ANSWER_METRICS = [
  ["all_citations_present", "정답 근거 인용 포함"],
  ["expected_status_pass", "기대 응답 상태 일치"],
  ["phrase_coverage", "필수 문구 포함"],
];

export function MeasuredCase({ value, mode = "answer" }: { value: Result; mode?: Run["mode"] }) {
  const metrics = mode === "retrieval" ? SEARCH_METRICS : ANSWER_METRICS;
  return <div className="ai-case-result">
    <div className="ai-inline">
      <Badge state={value.status === "error" ? "failed" : "completed"}>{RUN_STATES[value.status] ?? value.status}</Badge>
      <span>{duration(value.elapsed_ms)}</span><span>입력 {count(value.usage.input_tokens)} · 출력 {count(value.usage.output_tokens)} 토큰</span>
      <span>{money(value.usage.cost_usd)}</span>
    </div>
    {value.validation && <p className="ai-muted" title={value.validation}>{VALIDATION_NAMES[value.validation] ?? value.validation}</p>}
    {value.answer && <div className="ai-result-answer">{value.answer}</div>}
    {!!value.expected_sources?.length && <p className="ai-id">기대 근거 {value.expected_sources.join(" · ")}</p>}
    {!!value.sources?.length && <ul className="ai-source-list">{value.sources.map((source,index) => <li key={source.id}>
      <span>{source.title}{source.section ? " · " + source.section : ""}</span>
      <small>{mode === "retrieval" && (index + 1) + "위 · "}{source.id}
        {value.expected_sources?.includes(source.id) ? " · 기대 근거" : ""}{value.cited.includes(source.id) ? " · 답변 인용" : ""}</small>
    </li>)}</ul>}
    {!!value.missing_phrases?.length && <p className="ai-muted">빠진 필수 문구 {value.missing_phrases.join(" · ")}</p>}
    <div className="ai-inline">
      {metrics.map(([key,label]) => {
        const metric = value.metrics[key];
        return metric != null && <span key={key} className="ai-tag">{label} {typeof metric === "boolean" ? (metric ? "충족" : "미충족") : ratio(metric)}</span>;
      })}
    </div>
  </div>;
}

function RunResults({ id, runs }: { id: string; runs: Run[] }) {
  const [comparison, setComparison] = useState("");
  const query = useControl<RunDetail>(AI + "/runs/" + id, !!id,
    (value) => !value || ["queued", "running"].includes(value.run.state) ? 1200 : 0);
  const selected = query.data?.run.id === id ? query.data : null;
  const metrics = selected?.run.mode === "retrieval" ? SEARCH_METRICS : ANSWER_METRICS;
  const earlier = useControl<RunDetail>(AI + "/runs/" + comparison, !!comparison);
  const sameRuns = runs.filter(run => run.id !== id && run.state === "completed"
    && run.dataset_id === selected?.run.dataset_id && run.dataset_version === selected.run.dataset_version && run.mode === selected.run.mode);
  const previous = sameRuns.some(run => run.id === earlier.data?.run.id) ? earlier.data : null;
  function metric(data: RunDetail | null, key: string) {
    const value = data?.summary[key];
    return typeof value === "object" ? value : undefined;
  }
  return <>
    <QueryError error={query.error} retry={query.refresh} />
    {!selected && query.loading && <Loading />}
    {selected && <>
      <div className="ai-inline ai-run-heading">
        <h2>{selected.run.name}</h2>
        <Badge state={selected.run.state}>{RUN_STATES[selected.run.state] ?? selected.run.state}</Badge>
        <span>{selected.run.completed}/{selected.run.total}문항</span>
        <button className="ops-secondary" onClick={query.refresh}><RefreshCw size={14} />결과 갱신</button>
        <a className="ops-secondary" href={AI + "/runs/" + selected.run.id} download={selected.run.id + ".json"}><ArrowDownToLine size={14} />결과 JSON</a>
      </div>
      <p className="ai-muted">평가셋 v{selected.run.dataset_version} · 추정 비용 {money(String(selected.summary.known_cost_usd ?? "0"))} · 미산정 {String(selected.summary.unknown_cost ?? 0)}건</p>
      {!!sameRuns.length && <label className="ai-labeled">같은 평가셋 버전의 실행 비교
        <select value={comparison} onChange={event => setComparison(event.target.value)}>
          <option value="">비교 실행 선택</option>
          {sameRuns.map(run => <option key={run.id} value={run.id}>{run.name} · {dateTime(run.started_at)}</option>)}
        </select>
      </label>}
      <QueryError error={earlier.error} retry={earlier.refresh} />
      <div className="ai-metric-grid">
        {metrics.filter(([key]) => metric(selected,key)?.count).map(([key,label]) => {
          const current = metric(selected,key)!;
          const old = metric(previous,key)?.value;
          const delta = old != null && current.value != null ? ((current.value - old)*100).toFixed(1) : null;
          return <Stat key={key} label={label} value={ratio(current.value)}
            note={count(current.count) + "문항 기준" + (delta != null ? " · 이전 실행 대비 " + delta + "%p" : "")} />;
        })}
      </div>
      <div className="ai-run-cases">
        {selected.items.map((value,index) => <details key={index} open={selected.items.length === 1 || undefined}>
          <summary><span>{value.question}</span><span>{RUN_STATES[value.status] ?? value.status}</span></summary>
          <MeasuredCase value={value} mode={selected.run.mode} />
        </details>)}
        {!selected.items.length && <p className="ai-muted">완료한 문항이 들어오면 근거와 점수가 표시됩니다.</p>}
      </div>
    </>}
  </>;
}

export function AdminEvaluation() {
  const session = useAdmin();
  const canModel = session.permissions.includes("settings");
  const [location, setLocation] = useSearchParams();
  const urlRun = location.get("run") ?? "";
  const [datasetId, setDatasetId] = useState("");
  const [tab, setTab] = useState<"datasets" | "runs">(urlRun ? "runs" : "datasets");
  const index = useControl<{ items: Dataset[]; runs: Run[]; versions: PromptVersion[] }>(AI + "/datasets", true,
    value => tab === "runs" && value?.runs.some(row => row.state === "queued" || row.state === "running") ? 2000 : 0);
  const [newSet, setNewSet] = useState(false);
  const [name, setName] = useState("");
  const [importText, setImportText] = useState("");
  const [question, setQuestion] = useState("");
  const [sourceIds, setSourceIds] = useState("");
  const [phrases, setPhrases] = useState("");
  const [expectation, setExpectation] = useState("");
  const [variant, setVariant] = useState("PROMPT-base");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const id = datasetId || index.data?.items[0]?.id || "";
  const selectedRunId = (/^RUN-[a-f0-9]{12}$/.test(urlRun) && urlRun) || index.data?.runs[0]?.id || "";
  const datasetQuery = useControl<{ dataset: Dataset; items: DatasetItem[] }>(AI + "/datasets/" + id, !!id);
  const current = datasetQuery.data?.dataset.id === id ? datasetQuery.data : null;

  function setRunId(id: string) {
    const next = new URLSearchParams(location);
    next.set("run", id);
    setLocation(next, { replace: true });
  }

  async function update(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await action();
      index.refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "변경을 저장하지 못했어요.");
    } finally {
      setBusy(false);
    }
  }
  function createSet(event: FormEvent) {
    event.preventDefault();
    void update(async () => {
      const items: unknown = importText.trim() ? JSON.parse(importText) : [];
      if (!Array.isArray(items)) throw new Error("JSON 배열로 평가 문항을 입력해 주세요.");
      const result = await control<{ id: string }>(AI + "/datasets", "POST", { name, items });
      setDatasetId(result.id);
      setName("");
      setImportText("");
      setTab("datasets");
      setNewSet(false);
    });
  }
  function addCase(event: FormEvent) {
    event.preventDefault();
    void update(async () => {
      await control(AI + "/datasets/" + id + "/items", "POST", {
        question, expectation, source_ids: sourceIds.split(/[\s,]+/).filter(Boolean),
        phrases: phrases.split("\n").map(value => value.trim()).filter(Boolean),
      });
      setQuestion("");
      setSourceIds("");
      setPhrases("");
      setExpectation("");
      datasetQuery.refresh();
    });
  }
  function run(mode: "retrieval" | "answer") {
    if (!current) return;
    void update(async () => {
      const result = await control<{ id: string }>(AI + "/runs","POST",{
        dataset_id: id, mode, name: (current.dataset.name.slice(0,58) + (mode === "answer" ? " 답변 평가" : " 검색 평가")),
        prompt_id: variant,
      });
      setRunId(result.id);
      setTab("runs");
    });
  }
  return <>
    <PageTitle eyebrow="AI 운영" title="평가·실험" description="공개 규정 질문에 기대 근거를 지정하고, 검색과 실제 답변을 비교합니다.">
      <button className="ops-secondary" onClick={index.refresh}><RefreshCw size={14} />새로고침</button>
      <button className="ops-primary" onClick={() => { setError(""); setNewSet(true); }}><Plus size={15} />새 평가셋</button>
    </PageTitle>
    <QueryError error={index.error} retry={index.refresh} />
    {error && !newSet && <p className="ops-error" role="alert">{error}</p>}
    <div className="ops-segment ai-tabs">
      <button aria-pressed={tab === "datasets"} onClick={() => setTab("datasets")}>평가셋</button>
      <button aria-pressed={tab === "runs"} onClick={() => { setTab("runs"); index.refresh(); }}>실행 결과</button>
    </div>
    <div className="ai-split">
      <section className="ops-panel">
        <header><div><h2>{tab === "datasets" ? "평가셋 목록" : "실행 이력"}</h2></div></header>
        <div className="ai-selection-list">
          {tab === "datasets" ? index.data?.items.map(item =>
            <button key={item.id} aria-pressed={item.id === id} onClick={() => setDatasetId(item.id)}>
              <strong>{item.name}</strong><small>{item.count}문항 · v{item.revision}</small>
            </button>) : index.data?.runs.map(run =>
            <button key={run.id} aria-pressed={run.id === selectedRunId} onClick={() => setRunId(run.id)}>
              <strong>{run.name}</strong><small>{dateTime(run.started_at)} · {RUN_STATES[run.state] ?? run.state}</small>
            </button>)}
        </div>
        {index.loading && !index.data && <Loading />}
      </section>
      <section className="ops-panel ai-pad">
        {tab === "datasets" ? <>
          <QueryError error={datasetQuery.error} retry={datasetQuery.refresh} />
          {current ? <>
            <div className="ai-inline ai-run-heading"><h2>{current.dataset.name}</h2><span>{current.items.length}문항</span></div>
            <p className="ai-muted">문항에 기대 원문 ID를 넣으면 Precision@5와 Recall@5를 계산합니다. 자동 비교는 사람의 의미 평가와 별도로 표시합니다.</p>
            <div className="ai-run-toolbar">
              {canModel && <label>답변 프롬프트<select value={variant} onChange={event => setVariant(event.target.value)}>
                {index.data?.versions.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
              </select></label>}
              <button className="ops-primary" disabled={busy || !current.items.length} onClick={() => run("retrieval")}><FlaskConical size={14} />검색 평가 실행</button>
              {canModel && <button className="ops-secondary" disabled={busy || !current.items.length} onClick={() => run("answer")}>답변 평가 실행</button>}
            </div>
            <ul className="ai-case-questions">{current.items.map(item => <li key={item.id}><span>{item.question}</span>
              <small>{item.source_ids.length ? "기대 근거 " + item.source_ids.join(" · ") : "기대 근거 미지정"}</small></li>)}</ul>
            <form className="ai-form" onSubmit={addCase}>
              <h3>문항 추가</h3>
              <label>평가 질문<input required minLength={2} maxLength={500} value={question} onChange={event => setQuestion(event.target.value)} /></label>
              <label>기대 원문 ID<input value={sourceIds} onChange={event => setSourceIds(event.target.value)} placeholder="여러 ID는 쉼표로 구분" /></label>
              <label>필수 문구<textarea value={phrases} rows={2} onChange={event => setPhrases(event.target.value)} placeholder="한 줄에 한 문구" /></label>
              <label>기대 응답 상태<select value={expectation} onChange={event => setExpectation(event.target.value)}>
                <option value="">지정 안 함</option><option value="answered">답변 완료</option><option value="needs_review">확인 필요</option>
              </select></label>
              <button className="ops-secondary" disabled={busy}><Plus size={14} />문항 저장</button>
            </form>
          </> : datasetQuery.loading && id ? <Loading /> : <Empty title="평가셋을 선택해 주세요" description="평가셋을 만들고 비식별 시험 질문을 등록하세요." />}
        </> : selectedRunId ? <RunResults key={selectedRunId} id={selectedRunId} runs={index.data?.runs ?? []} />
          : <Empty title="실행 기록이 없습니다" description="평가셋에서 검색이나 답변 평가를 실행하면 여기에 결과가 저장됩니다." />}
      </section>
    </div>
    {newSet && <WorkspaceDialog title="새 평가셋" close={() => { if (!busy) setNewSet(false); }}>
      <form className="ai-form" onSubmit={createSet}>
        <label>평가셋 이름<input required minLength={2} maxLength={70} value={name} onChange={event => setName(event.target.value)} /></label>
        <label>문항 JSON 선택 입력<textarea rows={5} value={importText} onChange={event => setImportText(event.target.value)}
          placeholder={'[{"question":"병가 증빙 제출 시기는?","source_ids":[]}]'} /></label>
        {error && <p className="ops-error" role="alert">{error}</p>}
        <button className="ops-primary" disabled={busy}><Plus size={14} />평가셋 만들기</button>
      </form>
    </WorkspaceDialog>}
  </>;
}
