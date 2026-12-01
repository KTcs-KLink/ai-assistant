import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { HrError } from './api';
import { DraftEditor } from './EmployeeWorkCard';
import {
  buildMemoReport, downloadOriginalMemo, getMemoProfiles, isMemoReportId, memoReportFollowup, memoReportTitle,
  MEMO_REPORT_LIMIT, REPORT_TITLES, type MemoDraft, type MemoProfile, type MemoReportFollowup, type MemoReportId,
  type MemoReportMode, type OriginalFormBlock, type ReportColumn,
} from './memoReport';
import './memo-report.css';

const EXAMPLE = [
  '11월 25일 고객지원 주간회의. 참석자는 유진, 지민.',
  '금요일 배포 얘기 있었는데 아직 미정. 운영팀에 안내 문구 검토 요청해야 함.',
  '이번 주 기능 검증 8건 완료, 로그인 지연 2건 남음.',
  '다음 주 권한 오류 재현 테스트 예정.',
  '안내 문구는 수정안을 먼저 반영하기로 합의했다.',
  '변경 내용 초안 공유는 지민이 11월 27일까지 맡기로 했다.',
].join('\n');

type Catalog = Awaited<ReturnType<typeof getMemoProfiles>>;

export default function MemoReportCard({ initial, initialMemo, autoStart, active, turnId, onFollowupChange, onSaved, onProfileChange }: {
  initial: MemoReportMode;
  initialMemo: string;
  autoStart: boolean;
  active: boolean;
  turnId: string;
  onFollowupChange: (turnId: string, followup: MemoReportFollowup | null) => void;
  onSaved: () => void;
  onProfileChange: (profile: MemoReportId) => void;
}) {
  const id = useId();
  const memoBox = useRef<HTMLTextAreaElement>(null);
  const requestRef = useRef<AbortController>(null);
  const autoRequested = useRef(false);
  const resultView = useRef<HTMLElement>(null);
  const [profile, setProfile] = useState(initial);
  const [memo, setMemo] = useState(initialMemo);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [busy, setBusy] = useState(false);
  const [needsLogin, setNeedsLogin] = useState(false);
  const [error, setError] = useState('');
  const [copyStatus, setCopyStatus] = useState('');
  const [draft, setDraft] = useState<{ result: MemoDraft; memo: string; requested: MemoReportMode } | null>(null);
  const result = draft?.memo === memo && draft.requested === profile ? draft.result : null;
  const original = result?.original_hwp;
  const word = result?.original_word;
  const hasResult = !!result;
  const tooLong = memo.length > MEMO_REPORT_LIMIT;
  const selected = catalog?.profiles.find(option => option.id === (result?.profile ?? profile));
  const canGenerate = !!catalog && (profile === 'auto' || !!selected);
  const followup = useMemo(() => result && selected ? memoReportFollowup(result, memo, selected) : null,
    [result, memo, selected]);

  useEffect(() => {
    if (!active || busy || !followup) return;
    onFollowupChange(turnId, followup);
    return () => onFollowupChange(turnId, null);
  }, [active, busy, followup, onFollowupChange, turnId]);

  useEffect(() => {
    const current = new AbortController();
    if (!autoStart) memoBox.current?.focus({ preventScroll: true });
    void getMemoProfiles(current.signal).then(setCatalog).catch(reason => {
      if (current.signal.aborted) return;
      setNeedsLogin(reason instanceof HrError && [401, 403].includes(reason.status));
      setError(reason instanceof Error ? reason.message : '보고서 양식을 불러오지 못했어요.');
    });
    return () => {
      current.abort();
      requestRef.current?.abort();
    };
  }, [autoStart]);

  function changeMemo(text: string) {
    setMemo(text);
    setCopyStatus('');
    if (catalog) setError('');
  }

  const generate = useCallback(async () => {
    if (!canGenerate || !memo.trim() || tooLong || requestRef.current) return;
    const current = new AbortController();
    requestRef.current = current;
    setBusy(true);
    setError('');
    setCopyStatus('');
    try {
      const next = await buildMemoReport(profile, memo, current.signal);
      if (!current.signal.aborted) {
        setDraft({ result: next, memo, requested: profile });
        onProfileChange(next.profile);
      }
    } catch (reason) {
      if (!current.signal.aborted) {
        setNeedsLogin(reason instanceof HrError && [401, 403].includes(reason.status));
        setError(reason instanceof Error ? reason.message : '보고서를 작성하지 못했어요.');
      }
    } finally {
      if (requestRef.current === current) requestRef.current = null;
      if (!current.signal.aborted) setBusy(false);
    }
  }, [canGenerate, profile, memo, tooLong, onProfileChange]);

  useEffect(() => {
    if (!autoStart || !canGenerate || autoRequested.current) return;
    autoRequested.current = true;
    if (profile === initial && memo === initialMemo) void generate();
  }, [autoStart, canGenerate, profile, initial, memo, initialMemo, generate]);

  useEffect(() => {
    if (hasResult) resultView.current?.focus();
  }, [hasResult]);

  async function copyReport(report: MemoDraft) {
    if (!selected) return;
    const overview = report.fields.filter(field => field.kind !== 'multiline')
      .map(field => field.label + ': ' + (field.value || '미기재'));
    const sections = contentFields(report).map((field, index) => {
      const lines = reportLines(field.value);
      const columns = selected.sections.find(section => section.key === field.key)?.columns;
      const body = columns?.length
        ? [columns.map(column => column.label), ...tableRows(lines, columns)].map(row => row.join('\t')).join('\n')
        : lines.map(line => '- ' + line).join('\n');
      return (index + 2) + '. ' + field.label + '\n' + body;
    });
    try {
      await navigator.clipboard.writeText([
        report.title, ['1. ' + selected.overview_title, ...overview].join('\n'), ...sections,
        '양식 참고 · ' + selected.source_name + '\n' + selected.source_url,
      ].join('\n\n'));
      setCopyStatus('보고서 작성본을 복사했어요.');
    } catch {
      setCopyStatus('복사하지 못했어요. 보고서 내용을 선택해 복사해 주세요.');
    }
  }

  const title = result?.title ?? memoReportTitle(profile);
  const editor = <form className="employee-work-form" onSubmit={event => { event.preventDefault(); void generate(); }}>
      <div className="memo-report-options">
        <label htmlFor={id + '-profile'}>보고서 종류
          <select id={id + '-profile'} value={profile} disabled={!catalog || busy}
            onChange={event => {
              const next = event.target.value;
              if (next === 'auto' || isMemoReportId(next)) {
                setProfile(next);
                if (next !== 'auto') onProfileChange(next);
                setError('');
                setCopyStatus('');
              }
            }}>
            <option value="auto">내용에 맞게 자동 선택</option>
            {(catalog?.profiles ?? (initial === 'auto' ? [] : [{ id: initial, title: REPORT_TITLES[initial] }])).map(option =>
              <option key={option.id} value={option.id}>{option.title}</option>)}
          </select>
        </label>
        {profile === 'weekly_meeting' && !memo.trim() &&
          <button className="employee-work-button" type="button" disabled={busy}
            onClick={() => { changeMemo(EXAMPLE); memoBox.current?.focus(); }}>예시 메모 넣기</button>}
      </div>
      <label htmlFor={id + '-memo'}>회의 메모</label>
      <textarea id={id + '-memo'} ref={memoBox} rows={8} value={memo} readOnly={busy}
        aria-describedby={id + '-help'} aria-invalid={tooLong}
        placeholder="회의 중 적은 내용을 순서와 형식에 상관없이 여기에 적거나 붙여 넣으세요."
        onChange={event => changeMemo(event.target.value)} />
      <div className="memo-report-caption" id={id + '-help'}>
        <span>보고서 작성 시 감지된 연락처와 인증정보 등을 가린 메모를 OpenAI에 보냅니다.</span>
        <span>{memo.length.toLocaleString('ko-KR')} / {MEMO_REPORT_LIMIT.toLocaleString('ko-KR')}자</span>
      </div>
      {tooLong && <p role="alert" className="employee-work-error">메모가 6,000자를 넘었어요. 안건을 나눠 작성해 주세요.</p>}
      {selected && <details className="memo-report-details">
        <summary>이 보고서의 작성 기준</summary>
        <dl><dt>역할</dt><dd>{selected.role}</dd><dt>목표</dt><dd>{selected.goal}</dd>
          <dt>문체</dt><dd>{selected.style}</dd></dl>
        <ul>{selected.rules.map(rule => <li key={rule}>{rule}</li>)}</ul>
        <TemplateSource profile={selected} />
      </details>}
      <div className="employee-work-actions">
        <button type="submit" className="employee-work-button employee-work-primary"
          disabled={!canGenerate || !memo.trim() || tooLong || busy}>
          {busy ? '보고서 작성 중…' : result ? '보고서 다시 작성' : '보고서 작성'}
        </button>
      </div>
    </form>;

  return <section className="memo-report" aria-labelledby={id + '-title'}>
    <h3 id={id + '-title'}>{title}</h3>
    {busy && <p role="status">메모를 정리해 원본 양식에 작성하고 있어요.</p>}
    {error && <p className="employee-work-error" role="alert">{error}</p>}
    {needsLogin && <Link to="/hr/login?view=personal">개인 계정으로 로그인</Link>}
    {draft && !result && !busy && <p role="status">메모 또는 보고서 종류가 바뀌었어요. 보고서를 다시 작성해 주세요.</p>}
    {autoStart ? <details className="memo-report-details">
      <summary>입력 메모·양식 보기</summary>
      {editor}
    </details> : editor}
    {result && selected && <section className="employee-work-form memo-report-result" aria-label="보고서 작성 결과" ref={resultView} tabIndex={-1}>
      {active && !busy && followup && <p role="status">{followup.question}</p>}
      {(word?.status === 'ready' || original?.status === 'ready') && <div className="employee-work-actions">
        {word?.status === 'ready' && <button className="employee-work-button employee-work-primary" type="button"
          onClick={() => downloadOriginalMemo(word)}>{followup ? '검토용 Word 다운로드' : 'Word 완성본 다운로드'}</button>}
        {original?.status === 'ready' && <button className="employee-work-button" type="button"
          onClick={() => downloadOriginalMemo(original)}>작성된 원본 HWP 다운로드</button>}
      </div>}
      {word?.status === 'unavailable' && <p className="employee-work-error" role="alert">{word.message}</p>}
      {!word && original?.status === 'unavailable' && <p className="employee-work-error" role="alert">{original.message}</p>}
      {original?.status === 'ready'
        ? <OriginalForm title={result.title} layout={original.layout} profile={selected} />
        : <ReportDocument report={result} profile={selected} />}
      {result.masked && <p>메모에서 감지된 개인정보를 일부 가렸어요.</p>}
      {result.checks.length > 0 && <div className="employee-work-preview">
        <strong>확인 필요</strong>
        <ul>{result.checks.map((check, index) =>
          <li key={index}>{check.text}{check.sources.length > 0 &&
            <small>{check.sources.map(source => source.quote).join(' / ')}</small>}</li>)}</ul>
      </div>}
      {!result.draft && <>
        <div className="employee-work-actions">
          <button className="employee-work-button" type="button" onClick={() => void copyReport(result)}>보고서 복사</button>
          <Link to="/hr/login?view=personal">내 문서에 저장하려면 개인 로그인</Link>
        </div>
        {copyStatus && <p role="status">{copyStatus}</p>}
      </>}
      {result.evidence.length > 0 && <details className="memo-report-details">
        <summary>항목별 메모 근거</summary>
        <ul>{result.evidence.map((item, index) => <li key={index}><strong>{item.label}</strong> · {item.text}
          <small>{item.sources.map(source => source.quote).join(' / ')}</small></li>)}</ul>
      </details>}
      {result.remaining.length > 0 && <details className="memo-report-details">
        <summary>보고서 항목과 연결되지 않은 메모 ({result.remaining.length})</summary>
        <ul>{result.remaining.map(source => <li key={source.source_id}>{source.quote}</li>)}</ul>
      </details>}
      {result.draft && <details className="memo-report-details">
        <summary>내용 수정·완성본 저장</summary>
        <small>표는 한 줄에 한 항목을 씁니다. 줄 끝의 ‘· 열 이름: 값’을 수정하면 해당 칸에 반영됩니다.</small>
        <DraftEditor key={result.draft.id} draft={result.draft} onChanged={onSaved} onPreview={preview => {
          setDraft(current => {
            if (current?.result.draft?.id !== preview.item.id) return current;
            const fields = current.result.fields.map(field => ({ ...field, value: preview.item.values[field.key] ?? '' }));
            const original_hwp = preview.original_hwp ?? {
              status: 'unavailable', message: '수정된 원본 양식을 불러오지 못했어요.',
            };
            const original_word = preview.original_word;
            return { ...current, result: { ...current.result, fields, original_hwp, original_word } };
          });
        }} />
      </details>}
    </section>}
  </section>;
}

function contentFields(report: MemoDraft) {
  return report.fields.filter(field => field.kind === 'multiline' && (field.key !== 'review' || field.value));
}

function reportLines(value: string) {
  const missing = new Set(['', '-', '미정', '미입력', '미확인', '미기재', '확인 필요']);
  const lines = value.split('\n').map(line => line.trim().replace(/^-\s+/, '').trim()).filter(line => !missing.has(line));
  return lines.length ? lines : ['미기재'];
}

function tableRows(lines: string[], columns: ReportColumn[]) {
  const labels = new Map(columns.filter(column => column.key !== 'text').map(column => [column.label, column.key]));
  return lines.map(line => {
    const parts = line.split(' · ');
    const values = new Map<string, string>();
    while (parts.length > 1) {
      const part = parts.at(-1)!;
      const separator = part.indexOf(': ');
      const key = separator >= 0 ? labels.get(part.slice(0, separator)) : undefined;
      if (!key || values.has(key)) break;
      values.set(key, part.slice(separator + 2));
      parts.pop();
    }
    values.set('text', parts.join(' · '));
    return columns.map(column => values.get(column.key) || '미기재');
  });
}

function TemplateSource({ profile }: { profile: MemoProfile }) {
  return <small className="memo-report-template-source">양식 참고 ·{' '}
    <a href={profile.source_url} target="_blank" rel="noreferrer">{profile.source_name}</a>
  </small>;
}

function OriginalForm({ title, layout, profile }: { title: string; layout: OriginalFormBlock[]; profile: MemoProfile }) {
  return <article className="memo-report-document memo-original-form" aria-label={title + ' 원본 양식 미리보기'}>
    {layout.map((block, index) => block.kind === 'paragraph'
      ? <p key={index}>{block.text}</p>
      : <div key={index} className="memo-report-table-scroll" role="region" tabIndex={0}
          aria-label={title + ' 원본 표 ' + (index + 1)}>
        <table className={block.columns > 7 ? 'memo-original-wide' : undefined}>
          <tbody>{block.rows.map((row, rowIndex) => <tr key={rowIndex}>
            {row.map(cell => <td key={cell.column} rowSpan={cell.rowspan} colSpan={cell.colspan}
              className={cell.filled ? 'memo-original-filled' : undefined}>{cell.text}</td>)}
          </tr>)}</tbody>
        </table>
      </div>)}
    <TemplateSource profile={profile} />
  </article>;
}

function ReportDocument({ report, profile }: { report: MemoDraft; profile: MemoProfile }) {
  const metadata = report.fields.filter(field => field.kind !== 'multiline');
  return <article className="memo-report-document" aria-label={report.title + ' 본문'}>
    <h4>{report.title}</h4>
    <h5>1. {profile.overview_title}</h5>
    <dl className="memo-report-fields">
      {metadata.map(field => <div key={field.key}><dt>{field.label}</dt><dd>{field.value || '미기재'}</dd></div>)}
    </dl>
    {contentFields(report).map((field, index) => {
      const lines = reportLines(field.value);
      const columns = profile.sections.find(section => section.key === field.key)?.columns;
      return <section key={field.key}>
        <h5>{index + 2}. {field.label}</h5>
        {columns?.length ? <div className="memo-report-table-scroll" role="region" tabIndex={0} aria-label={field.label + ' 표'}>
          <table><thead><tr>{columns.map(column => <th key={column.key} scope="col">{column.label}</th>)}</tr></thead>
            <tbody>{tableRows(lines, columns).map((row, i) =>
              <tr key={i}>{row.map((value, j) => <td key={columns[j].key}>{value}</td>)}</tr>)}</tbody>
          </table>
        </div> : <ul>{lines.map((line, i) => <li key={i}>{line}</li>)}</ul>}
      </section>;
    })}
    <TemplateSource profile={profile} />
  </article>;
}
