import { useState, type FormEvent } from "react";
import { GitBranch, Play, RefreshCw, Save } from "lucide-react";
import { control, dateTime, useControl } from "../operations";
import { AI, type PromptVersion, type Result } from "./aiOps";
import { MeasuredCase } from "./AiEvaluation";
import { Badge, Loading, PageTitle, QueryError } from "./ui";

interface PromptCatalog {
  base: string;
  base_version: string;
  active_id: string;
  release: { version_id: string; revision: number; updated_at: string | null };
  versions: PromptVersion[];
  tones: Record<string, string>;
  formats: Record<string, string>;
}

export function AdminPrompts() {
  const query = useControl<PromptCatalog>(AI + "/prompts");
  const [tab, setTab] = useState<"versions" | "playground">("versions");
  const [id, setId] = useState("");
  const [name, setName] = useState("");
  const [tone, setTone] = useState("default");
  const [format, setFormat] = useState("default");
  const [question, setQuestion] = useState("");
  const [left, setLeft] = useState("PROMPT-base");
  const [right, setRight] = useState("");
  const [results, setResults] = useState<Result[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const data = query.data;
  const version = data?.versions.find(row => row.id === (id || data.active_id)) ?? data?.versions[0];
  const active = data?.versions.find(row => row.id === data.active_id);
  const available = data?.versions.filter(row => row.compatible) ?? [];
  const candidate = right || available.find(row => row.id !== left)?.id || "";

  async function change(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "요청을 완료하지 못했어요.");
    } finally {
      setBusy(false);
    }
  }
  function create(event: FormEvent) {
    event.preventDefault();
    void change(async () => {
      const saved = await control<PromptVersion>(AI + "/prompts", "POST", { name, tone, format });
      setId(saved.id);
      setName("");
      query.refresh();
    });
  }
  function release() {
    if (!version || !data) return;
    void change(async () => {
      await control(AI + "/prompts/release","POST", {
        version_id: version.id, revision: data.release.revision, confirmed: true,
      });
      query.refresh();
    });
  }
  function compare(event: FormEvent) {
    event.preventDefault();
    setResults([]);
    void change(async () => {
      const response = await control<{ items: Result[] }>(AI + "/playground","POST",{ question, versions: [left,candidate] });
      setResults(response.items);
    });
  }
  return <>
    <PageTitle eyebrow="AI 운영" title="프롬프트 버전" description="규정 답변의 표현 설정을 버전으로 관리하고, 비교한 버전을 운영에 적용합니다.">
      <button className="ops-secondary" onClick={query.refresh}><RefreshCw size={14} />새로고침</button>
    </PageTitle>
    <QueryError error={query.error} retry={query.refresh} />
    {query.loading && !data && <Loading />}
    {data && <>
      <div className="ai-active-prompt"><GitBranch size={19} />
        <div><small>현재 운영 버전</small><strong>{active?.name ?? "기본 근거 답변"}</strong></div>
        <span className="ai-id">{data.active_id}</span>
        {data.release.updated_at && <span>{dateTime(data.release.updated_at)} 적용</span>}
      </div>
      <div className="ops-segment ai-tabs">
        <button aria-pressed={tab === "versions"} onClick={() => { setTab("versions"); setError(""); }}>버전 관리</button>
        <button aria-pressed={tab === "playground"} onClick={() => { setTab("playground"); setError(""); }}>답변 비교</button>
      </div>
      {error && <p className="ops-error" role="alert">{error}</p>}
      {tab === "versions" ? <div className="ai-split">
        <section className="ops-panel">
          <header><div><h2>버전 이력</h2></div></header>
          <div className="ai-selection-list">
            {data.versions.map(row => <button key={row.id} aria-pressed={row.id === version?.id} onClick={() => setId(row.id)}>
              <strong>{row.name}</strong>
              <small>{row.id === data.active_id ? "운영 중" : row.compatible ? "등록됨" : "이전 기본 버전"} · {row.created_at ? dateTime(row.created_at) : "기본 제공"}</small>
            </button>)}
          </div>
        </section>
        <section className="ops-panel ai-pad">
          {version && <>
            <div className="ai-inline ai-run-heading">
              <h2>{version.name}</h2>
              <Badge state={version.id === data.active_id ? "completed" : "queued"}>{version.id === data.active_id ? "운영 중" : "선택한 버전"}</Badge>
            </div>
            <p className="ai-muted">기본 프롬프트 {version.base_version}</p>
            <p className="ai-id">{version.sha256}</p>
            <div className="ai-prompt-preview">{version.addition || "기본 응답 표현을 사용합니다."}</div>
            <div className="ai-inline ai-wrap">
              <button className="ops-primary" onClick={release} disabled={busy || query.loading || !version.compatible || version.id === data.active_id}>
                {version.id === "PROMPT-base" ? "기본 버전으로 복원" : "선택 버전 운영 적용"}
              </button>
              <small>새로 생성되는 규정 답변에 적용됩니다.</small>
            </div>
            <details className="ai-base-prompt"><summary>기본 근거 작성 지침</summary><pre>{data.base}</pre></details>
          </>}
          <form className="ai-form ai-new-version" onSubmit={create}>
            <h3>새 버전 등록</h3>
            <label>버전 이름<input value={name} required minLength={2} maxLength={70} onChange={event => setName(event.target.value)} /></label>
            <div className="ai-form-pair">
              <label>응답 문체<select value={tone} onChange={event => setTone(event.target.value)}>
                {Object.entries(data.tones).map(([value,label]) => <option key={value} value={value}>{label}</option>)}
              </select></label>
              <label>답변 구성<select value={format} onChange={event => setFormat(event.target.value)}>
                {Object.entries(data.formats).map(([value,label]) => <option key={value} value={value}>{label}</option>)}
              </select></label>
            </div>
            <button className="ops-secondary" disabled={busy}><Save size={14} />버전 등록</button>
          </form>
        </section>
      </div> : <section className="ops-panel ai-pad">
        <form className="ai-form" onSubmit={compare}>
          <h2>같은 질문으로 비교하기</h2>
          <p className="ai-muted">공개 규정에 대한 비식별 질문을 사용합니다. 비교 실행은 선택한 두 버전으로 답변을 생성하며 모델 사용량이 집계됩니다.</p>
          <label>비교 질문<textarea required minLength={2} maxLength={500} rows={3} value={question} onChange={event => setQuestion(event.target.value)} /></label>
          <div className="ai-form-pair">
            <label>첫 번째 버전<select value={left} onChange={event => setLeft(event.target.value)}>
              {available.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
            </select></label>
            <label>두 번째 버전<select value={candidate} onChange={event => setRight(event.target.value)}>
              <option value="">비교 버전 선택</option>
              {available.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
            </select></label>
          </div>
          <button className="ops-primary" disabled={busy || !candidate || left === candidate}><Play size={14} />{busy ? "비교 실행 중…" : "두 버전으로 답변 비교"}</button>
        </form>
        {!!results.length && <div className="ai-compare-grid">
          {results.map((result,index) => <section key={index}>
            <h3>{data.versions.find(row => row.id === result.prompt_id)?.name ?? result.prompt_id}</h3>
            <MeasuredCase value={result} />
          </section>)}
        </div>}
      </section>}
    </>}
  </>;
}
