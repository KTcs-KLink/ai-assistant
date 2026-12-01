import { useEffect, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { HR, HrError, request } from './api';

const ROOT = HR + '/attendance';
const ROLES = {employee:'직원', manager:'팀장', hr:'인사 담당자', executive:'경영진'};
const STATUS: Record<string, string> = {submitted:'결재 대기', approved:'승인', rejected:'반려',
  returned:'보완 요청', applied:'원장 반영'};
const KINDS: Record<string, string> = {correction:'근태 정정', remote:'재택근무', flex:'유연근무',
  trip:'출장', schedule:'교대근무 초안'};

type Session = {role:keyof typeof ROLES; teams:string[]; grants:string[]; writes_enabled:boolean};
type Form = {kind:keyof typeof KINDS; date:string; values?:Record<string,string>; teams?:string[]};
type Approval = {id:string; title:string; status:string; person:string; start:string; end:string; reflected?:string};
type Table = {title:string; columns:string[]; rows:string[][]};
export type AttendanceResponse = {
  title:string; text:string; tables:Table[]; sources:{title:string; url:string|null}[];
  form?:Form; approvals?:Approval[]; can_review?:boolean; followups?:string[];
};
type Shift = {id:string; date:string; label:string; people:number; selected:string[]; start:string; end:string};
type DraftReceipt = {preview:{draft:Record<string,unknown>; signature:string; key:string}; warnings:string[];
  writes_enabled:boolean; details:{shifts?:Shift[]; roster?:{id:string;label:string}[]; policy?:string;
    review?:{person:string;kind:string;start:string;end:string;application:Record<string,string|number>}}};

function message(reason:unknown) {
  return reason instanceof Error ? reason.message : '회사 근태 요청의 응답을 확인해 주세요.';
}

export function useCompanyAttendance(enabled = true) {
  const [configured, setConfigured] = useState<boolean | null>(null);
  const [session, setSession] = useState<Session | null>(null);
  const [failure, setFailure] = useState('');
  useEffect(() => {
    if (!enabled) return;
    const control = new AbortController();
    async function load() {
      try {
        const info = await request<{configured:boolean}>(ROOT + '/connection', 'GET', undefined, control.signal);
        if (control.signal.aborted) return;
        setConfigured(info.configured === true);
        if (!info.configured) return;
        const identity = await request<Session>(ROOT + '/session', 'GET', undefined, control.signal);
        if (!control.signal.aborted && identity.role in ROLES) setSession(identity);
      } catch (error) {
        if (control.signal.aborted) return;
        if (!(error instanceof HrError) || error.status !== 401) setFailure(message(error));
        setConfigured(value => value ?? false);
      }
    }
    void load();
    return () => control.abort();
  }, [enabled]);
  async function logout() {
    try {
      await request<void>(ROOT + '/session', 'DELETE');
      window.location.assign('/hr/assistant');
    } catch (error) {
      setFailure(message(error));
    }
  }
  return {configured, session, failure, logout};
}

export async function companyAttendanceQuery(question:string, signal?:AbortSignal) {
  const response = await request<{handled:boolean; result?:AttendanceResponse}>(ROOT + '/query', 'POST', {question}, signal);
  return response.handled ? response.result : undefined;
}

export function CompanyAttendanceAccess({state}: {state:ReturnType<typeof useCompanyAttendance>}) {
  if (state.configured === null) return null;
  if (state.session) return <>
    <Link className="sa-toolbar-button" to="/hr/company-attendance">회사 근태 · {ROLES[state.session.role]}</Link>
    <button className="sa-toolbar-button" type="button" onClick={() => void state.logout()}>회사 접속 종료</button>
  </>;
  if (state.configured) return <a className="sa-toolbar-button" href={ROOT + '/authorize'}>회사 계정 접속</a>;
  return null;
}

function Field({label, name, type='text', required=false, value, maxLength}: {
  label:string; name:string; type?:string; required?:boolean; value?:string; maxLength?:number;
}) {
  return <label className="employee-work-field"><span>{label}</span>
    <input name={name} type={type} defaultValue={value} required={required} maxLength={maxLength}
      min={type==='number' ? 0 : undefined} max={type==='number' ? 1_000_000_000 : undefined} />
  </label>;
}

function ApplicationFields({form, evidence, setEvidence}: {form:Form; evidence:string; setEvidence:(value:string)=>void}) {
  const correction = form.kind === 'correction';
  const values = form.values ?? {};
  return <>
    <Field label={correction ? '정정할 날짜' : '시작일'} name="start" type="date" value={form.date} required />
    {!correction && <Field label="종료일" name="end" type="date" value={form.date} required />}
    {correction && <>
      <Field label="실제 출근 시각" name="check_in" type="time" value={values.check_in} />
      <Field label="실제 퇴근 시각" name="check_out" type="time" value={values.check_out} />
      <Field label="다음 날 퇴근한 경우 퇴근일" name="check_out_day" type="date" value={values.end_day} />
      <label className="employee-work-field"><span>증빙 여부</span>
        <select name="evidence_status" required value={evidence} onChange={event=>setEvidence(event.target.value)}>
          <option value="">선택</option><option value="none">없음</option><option value="available">있음</option>
        </select>
      </label>
      {evidence === 'available' && <Field label="회사 시스템 증빙 번호" name="evidence_ref" maxLength={96} required />}
    </>}
    {form.kind === 'remote' && <Field label="근무 장소" name="location" maxLength={120} required />}
    {form.kind === 'flex' && <>
      <Field label="희망 시작 시각" name="work_start" type="time" required />
      <Field label="희망 종료 시각" name="work_end" type="time" required />
    </>}
    {form.kind === 'trip' && <>
      <Field label="출장 목적지" name="destination" maxLength={120} required />
      <Field label="예상 경비(원)" name="cost_krw" type="number" required />
    </>}
    <label className="employee-work-field"><span>{form.kind==='trip' ? '출장 목적' : '신청 사유'}</span>
      <textarea name="reason" defaultValue={values.reason} maxLength={600} required rows={2} />
    </label>
  </>;
}

const FIELD_LABELS: Record<string,string> = {kind:'신청 유형', start:'시작일', end:'종료일', reason:'사유',
  check_in:'정정 출근', check_out:'정정 퇴근', check_out_day:'퇴근일', evidence_status:'증빙 여부', evidence_ref:'증빙 번호',
  location:'근무 장소', work_start:'희망 시작', work_end:'희망 종료', destination:'목적지', cost_krw:'예상 경비(원)'};
const DECISIONS: Record<string,string> = {approved:'승인', returned:'보완 요청', rejected:'반려'};

function DraftEditor({form, approval}: {form?:Form; approval?:Approval}) {
  const [draft, setDraft] = useState<DraftReceipt | null>(null);
  const [receipt, setReceipt] = useState<{label:string;approval_id:string} | null>(null);
  const [assignments, setAssignments] = useState<Record<string,string[]>>({});
  const [evidence, setEvidence] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [changed, setChanged] = useState(false);

  async function preview(payload:Record<string,unknown>) {
    setBusy(true);
    setError('');
    try {
      const response = await request<DraftReceipt>(ROOT + '/draft/preview', 'POST', payload);
      setDraft(response);
      setAssignments(Object.fromEntries((response.details.shifts ?? []).map(row=>[row.id,row.selected])));
      setChanged(false);
    } catch (reason) {
      setError(message(reason));
    } finally {
      setBusy(false);
    }
  }
  function formSubmit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = Object.fromEntries([...new FormData(event.currentTarget)].filter(([,value])=>value !== ''));
    if (approval) {
      void preview({kind:'review',approval_id:approval.id,...values});
    } else if (form?.kind === 'schedule') {
      void preview({kind:'schedule',...values});
    } else if (form) {
      const application:Record<string,unknown> = {kind:form.kind,...values};
      if (form.kind === 'correction') application.end = application.start;
      if (form.kind === 'trip') application.cost_krw = Number(application.cost_krw);
      void preview({kind:'application',application});
    }
  }
  async function confirm() {
    if (!draft || changed) return;
    setError('');
    setBusy(true);
    try {
      setReceipt(await request<{label:string;approval_id:string}>(ROOT + '/draft/confirm', 'POST',
        {preview:draft.preview,confirmed:true}));
    } catch (reason) {
      setError(message(reason));
    } finally {
      setBusy(false);
    }
  }

  if (receipt) return <p role="status">{receipt.label} · 접수 번호 {receipt.approval_id}</p>;
  const application = draft?.details.review?.application
    ?? (draft?.preview.draft.application as Record<string,string|number> | undefined);
  return <div className="employee-work-actions">
    {!draft && <form className="employee-work-fields" onSubmit={formSubmit}>
      {approval ? <>
        <label className="employee-work-field"><span>결재 처리</span>
          <select name="decision" required defaultValue=""><option value="">선택</option>
            {Object.entries(DECISIONS).map(([value,label])=><option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <Field label="처리 사유(반려·보완 요청 시 필수)" name="reviewer_note" maxLength={400} />
      </> : form?.kind === 'schedule' ? <>
        <label className="employee-work-field"><span>담당 팀</span>
          <select name="team_id" required defaultValue=""><option value="">선택</option>
            {form.teams?.map(team => <option value={team} key={team}>{team}</option>)}
          </select>
        </label>
        <Field label="편성 시작일" name="start" type="date" value={form.date} required />
        <Field label="편성 종료일" name="end" type="date" required />
      </> : form && <ApplicationFields form={form} evidence={evidence} setEvidence={setEvidence} />}
      <button className="employee-work-button employee-work-primary" type="submit" disabled={busy}>내용 미리보기</button>
    </form>}
    {draft && <section className="employee-work-result" aria-label="미리보기">
      <h4>이 내용으로 진행할까요?</h4>
      {application && <dl>{Object.entries(application).filter(([,value])=>value != null).map(([key,value]) =>
        <div key={key}><dt>{FIELD_LABELS[key] ?? key}</dt>
          <dd>{key==='kind' ? KINDS[String(value)] : key==='evidence_status' ? value==='available'?'있음':'없음' : value}</dd></div>)}</dl>}
      {draft.details.review && <p>{draft.details.review.person} · {draft.details.review.kind} · {draft.details.review.start} ~ {draft.details.review.end}
        {' · '}{DECISIONS[String(draft.preview.draft.decision)]}</p>}
      {draft.details.policy && <p>편성 기준 {draft.details.policy}</p>}
      {draft.details.shifts?.map(row=><label className="employee-work-field" key={row.id}>
        <span>{row.date} {row.label} · {row.start.slice(11,16)} ~ {row.end.slice(0,10) === row.date ? '' : '다음 날 '}{row.end.slice(11,16)}
          {' · 필요 '}{row.people}명</span>
        <select multiple value={assignments[row.id] ?? []} disabled={busy} onChange={event=>{
          const values=Array.from(event.currentTarget.selectedOptions, item=>item.value);
          setAssignments(previous=>({...previous,[row.id]:values}));
          setChanged(true);
        }}>{draft.details.roster?.map(member=><option key={member.id} value={member.id}>{member.label}</option>)}</select>
      </label>)}
      {draft.warnings.length > 0 && <ul>{draft.warnings.map((warning,index)=><li key={index}>{warning}</li>)}</ul>}
      {!draft.writes_enabled && <p>회사 시스템의 쓰기 연결이 승인되면 이 화면에서 확인할 수 있습니다.</p>}
      <button className="employee-work-button" type="button" disabled={busy} onClick={()=>setDraft(null)}>입력 다시 하기</button>
      {changed ? <button type="button" className="employee-work-button" disabled={busy}
        onClick={()=>void preview({...draft.preview.draft,assignments})}>수정한 교대 초안 다시 확인</button>
        : <button className="employee-work-button employee-work-primary" type="button" disabled={busy || !draft.writes_enabled}
          onClick={()=>void confirm()}>{form?.kind==='schedule'?'교대 초안 저장 확인':approval?'결재 처리 확인':'결재 요청 확인'}</button>}
    </section>}
    {error && <p className="employee-work-error" role="alert">{error}</p>}
  </div>;
}

export function CompanyAttendanceMessage({result, ask}: {result:AttendanceResponse; ask:(question:string)=>void}) {
  const [review, setReview] = useState<Approval>();
  return <section className="employee-work-result" aria-label={result.title}>
    <h3>{result.title}</h3><p>{result.text}</p>
    {result.tables.map(grid => <div className="employee-work-table" key={grid.title}>
      <table><caption>{grid.title}</caption><thead><tr>{grid.columns.map(column=><th key={column} scope="col">{column}</th>)}</tr></thead>
        <tbody>{grid.rows.map((row,index)=><tr key={index}>{row.map((cell,i)=><td key={i}>{cell}</td>)}</tr>)}</tbody>
      </table>
    </div>)}
    {result.sources.length > 0 && <details className="chat-rule-basis"><summary>근거 및 출처</summary>
      <ul>{result.sources.map((source,index)=><li key={index}>{source.url?.startsWith('https://')
        ? <a href={source.url} target="_blank" rel="noreferrer">{source.title}</a> : source.title}</li>)}</ul>
    </details>}
    {result.followups?.map(question=><button className="employee-work-button" key={question} type="button"
      onClick={()=>ask(question)}>{question}</button>)}
    {result.form && <DraftEditor form={result.form}/>}
    {result.approvals?.map(item=><div key={item.id}>
      <p>{item.person} · {item.title} · {item.start} ~ {item.end} · {STATUS[item.status] ?? item.status}
        {item.reflected && ' · 원장 근무 유형 ' + KINDS[item.reflected]}</p>
      {result.can_review && item.status==='submitted' && <button className="employee-work-button" type="button"
        onClick={()=>setReview(item)}>결재 내용 검토</button>}
      {review?.id===item.id && <DraftEditor key={item.id} approval={item}/>}
    </div>)}
  </section>;
}

export const ATTENDANCE_PROMPTS: Record<Session['role'], string[]> = {
  employee: ['이번 주 근무시간 조회해줘','내가 처리할 근태 마감만 보여줘','근태 정정 신청서를 작성해줘',
    '재택근무 신청서를 작성해줘','유연근무 신청서를 작성해줘','출장 신청서를 작성해줘','내 근태 결재 상태 알려줘','근태 알림 보여줘'],
  manager: ['팀 근태 마감 현황을 보여줘','팀 근태 결재 대기 목록 보여줘','교대근무 초안을 작성해줘','근태 알림 보여줘'],
  hr: ['담당 직원 근태 이상을 보여줘','근태 결재 대기 목록 보여줘','부서 근태 리포트를 보여줘','교대근무 초안을 작성해줘','근태 알림 보여줘'],
  executive: ['이번 달 부서 근태 리포트를 보여줘','지난달 부서 근태 리포트를 보여줘','부서 근태 추이를 보여줘'],
};

export function CompanyAttendanceConsole() {
  const state = useCompanyAttendance();
  const [question,setQuestion] = useState('');
  const [result,setResult] = useState<AttendanceResponse>();
  const [error,setError] = useState('');
  const [pending,setPending] = useState(false);
  async function ask(text:string) {
    setQuestion(text);
    setError('');
    setPending(true);
    try {
      const response = await companyAttendanceQuery(text);
      if (!response) throw new Error('근태 현황이나 결재에 관해 입력해 주세요.');
      setResult(response);
    } catch (reason) {
      setError(message(reason));
    } finally {
      setPending(false);
    }
  }
  return <div className="employee-work-result">
    <h1>회사 근태 관리</h1>
    {state.configured && <CompanyAttendanceAccess state={state}/>}
    {state.configured === null && <p role="status">회사 근태 연결을 확인하고 있습니다.</p>}
    {state.configured === false && <p>회사 SSO와 근태 원장·전자결재 MCP 연결이 필요합니다. 직접 입력한 근무시간은 <Link to="/hr/assistant">AI 업무 도우미</Link>에서 계산할 수 있습니다.</p>}
    {state.configured && !state.session && <p>회사 계정으로 접속해 담당 범위의 근태를 확인하세요.</p>}
    {state.session && <>
      <div className="employee-work-actions">{ATTENDANCE_PROMPTS[state.session.role].map(text=>
        <button className="employee-work-button" type="button" key={text} disabled={pending} onClick={()=>void ask(text)}>{text}</button>)}</div>
      <form onSubmit={event=>{event.preventDefault();if(question.trim())void ask(question.trim());}}>
        <label className="employee-work-field"><span>회사 근태 질문</span>
          <input value={question} onChange={event=>setQuestion(event.target.value)} maxLength={500} required />
        </label>
        <button className="employee-work-button employee-work-primary" type="submit" disabled={pending}>확인</button>
      </form>
      {pending && <p role="status">회사 근태 도구에서 확인하고 있습니다.</p>}
      {result && <CompanyAttendanceMessage key={question + JSON.stringify(result.form)} result={result} ask={text=>void ask(text)}/>}
    </>}
    {(error || state.failure) && <p role="alert" className="employee-work-error">{error || state.failure}</p>}
  </div>;
}
