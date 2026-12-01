import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { ArrowLeft, ArrowRight, Check, ChevronDown, FileSpreadsheet, GitCompareArrows, LockKeyhole, Upload, X } from 'lucide-react';
import {
  fields, findingLabels, headerText, mapColumns, missingColumns, readApprovals, readAttendance, reconcile, suggestedSelection,
  type FindingKind, type Period, type Role, type Selection, type Sheet,
} from './leaveReconciliationData';
import type { FileResult } from './leaveFiles.worker';
import './leave-reconciliation.css';

type ImportedFile = { name: string; sheets: Sheet[]; selection: Selection };
type InputFile = { reading?: boolean; error?: string; data?: ImportedFile };
const kinds = Object.keys(findingLabels) as FindingKind[];
const descriptions: Record<FindingKind, string> = {
  missing: '승인된 휴가가 근태에 없음',
  canceled: '취소된 휴가가 근태에 남아 있음',
  half: '승인과 근태의 오전·오후가 반대임',
};
const fileLabels: Record<Role, string> = { approvals: '휴가 승인 내역', attendance: '근태 내역' };

function ImportCard({ role, input, onChange }: { role: Role; input: InputFile; onChange: (input: InputFile) => void }) {
  const loading = useRef<{ worker: Worker; timer: number } | null>(null);
  const mappingPanel = useRef<HTMLDetailsElement>(null);
  const stop = useCallback(() => {
    const current = loading.current;
    if (!current) return;
    current.worker.terminate();
    window.clearTimeout(current.timer);
    loading.current = null;
  }, []);

  useEffect(() => stop, [stop]);

  function read(file: File) {
    stop();
    onChange({ reading: true });
    try {
      const worker = new Worker(new URL('./leaveFiles.worker.ts', import.meta.url), { type: 'module' });
      const timer = window.setTimeout(() => {
        stop();
        onChange({ error: '파일을 읽는 시간이 오래 걸립니다. 기간을 나눠서 다시 선택해 주세요.' });
      }, 30000);
      loading.current = { worker, timer };
      worker.onmessage = ({ data }: MessageEvent<FileResult>) => {
        stop();
        if ('error' in data) onChange({ error: data.error });
        else onChange({ data: { name: file.name, sheets: data.sheets, selection: suggestedSelection(data.sheets, role) } });
      };
      worker.onerror = () => {
        stop();
        onChange({ error: '파일을 읽을 수 없습니다. CSV 또는 .xlsx로 다시 내보내 주세요.' });
      };
      worker.postMessage(file);
    } catch {
      stop();
      onChange({ error: '이 브라우저에서 파일 읽기를 시작할 수 없습니다.' });
    }
  }

  const { data } = input;
  const selection = data?.selection;
  const sheet = selection ? data?.sheets[selection.sheet] : undefined;
  const unmapped = selection ? missingColumns(role, selection.columns).length : 0;
  useEffect(() => {
    if (unmapped && mappingPanel.current) mappingPanel.current.open = true;
  }, [unmapped]);
  const setSelection = (next: Selection) => {
    if (data) onChange({ data: { ...data, selection: next } });
  };

  return <section className="leave-audit-file" aria-label={fileLabels[role]}>
    <header>
      <span className="leave-audit-file-icon"><FileSpreadsheet size={21} aria-hidden="true" /></span>
      <div><h2>{fileLabels[role]}</h2><p>{role === 'approvals' ? '승인·취소 상태가 담긴 ERP 파일' : '날짜별로 실제 반영된 근태 파일'}</p></div>
    </header>
    <div className={'leave-audit-picker' + (data ? ' has-file' : '')}>
      {data && <div className="leave-audit-file-name">
        <strong title={data.name}>{data.name}</strong>
        <small>{(sheet?.rows.length ?? 0).toLocaleString()}행 · {sheet?.name}</small>
      </div>}
      <label className="leave-audit-file-button">
        <Upload size={16} aria-hidden="true" />
        <span>{input.reading ? '파일 읽는 중…' : data ? '파일 바꾸기' : '파일 선택'}</span>
        <input aria-label={fileLabels[role] + ' 파일 선택'} type="file" accept=".csv,.xlsx" disabled={input.reading}
          onChange={event => {
            const file = event.currentTarget.files?.[0];
            event.currentTarget.value = '';
            if (file) read(file);
          }} />
      </label>
      {data ? <button className="leave-audit-icon-button" type="button" aria-label={fileLabels[role] + ' 지우기'} onClick={() => onChange({})}>
        <X size={17} aria-hidden="true" />
      </button> : !input.reading && <small>CSV, XLSX · 10MB 이하</small>}
    </div>
    {input.error && <p className="leave-audit-error" role="alert">{input.error}</p>}
    {data && selection && sheet && <details className="leave-audit-mapping" ref={mappingPanel}>
      <summary>
        {unmapped ? '열 지정 필요' : <><Check size={15} aria-hidden="true" /> 대조할 열 확인</>}
        <ChevronDown size={15} aria-hidden="true" />
      </summary>
      <div className="leave-audit-field-grid">
        {data.sheets.length > 1 && <label>시트
          <select value={selection.sheet} onChange={event => setSelection(suggestedSelection(data.sheets, role, Number(event.target.value)))}>
            {data.sheets.map((option, index) => <option key={index} value={index}>{option.name}</option>)}
          </select>
        </label>}
        <label>열 제목 행
          <select value={selection.header} onChange={event => {
            const header = Number(event.target.value);
            setSelection({ ...selection, header, columns: mapColumns(sheet.rows[header], role) });
          }}>
            {sheet.rows.slice(0, 40).map((row, index) => <option key={index} value={index}>
              {index + 1}행{row.some(Boolean) ? ' · ' + row.find(Boolean)?.toString().slice(0, 28) : ''}
            </option>)}
          </select>
        </label>
        {fields[role].map(field => <label key={field.key}>{field.label}{field.required && <small>필수</small>}
          <select value={selection.columns[field.key] ?? ''} aria-invalid={field.required && selection.columns[field.key] === undefined}
            onChange={event => {
              const columns = { ...selection.columns };
              if (event.target.value) columns[field.key] = Number(event.target.value);
              else delete columns[field.key];
              setSelection({ ...selection, columns });
            }}>
            <option value="">{field.required ? '열을 선택해 주세요' : '선택 안 함'}</option>
            {sheet.rows[selection.header]?.map((cell, index) =>
              <option key={index} value={index}
                disabled={Object.entries(selection.columns).some(([key, value]) => key !== field.key && value === index)}>
                {headerText(cell, index)}
              </option>)}
          </select>
        </label>)}
      </div>
    </details>}
  </section>;
}

export default function LeaveReconciliation() {
  const [inputs, setInputs] = useState<Record<Role, InputFile>>({ approvals: {}, attendance: {} });
  const [customPeriod, setCustomPeriod] = useState<Period | null>(null);
  const [result, setResult] = useState<(ReturnType<typeof reconcile> & { period: Period; skipped: number }) | null>(null);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState<FindingKind | 'all'>('all');
  const [visible, setVisible] = useState(50);
  const resultHeading = useRef<HTMLHeadingElement>(null);
  const approvalInput = inputs.approvals.data;
  const attendanceInput = inputs.attendance.data;
  const approval = useMemo(() => approvalInput && !missingColumns('approvals', approvalInput.selection.columns).length
    ? readApprovals(approvalInput.sheets[approvalInput.selection.sheet], approvalInput.selection) : null, [approvalInput]);
  const attendance = useMemo(() => attendanceInput && !missingColumns('attendance', attendanceInput.selection.columns).length
    ? readAttendance(attendanceInput.sheets[attendanceInput.selection.sheet], attendanceInput.selection) : null, [attendanceInput]);
  const period = customPeriod ?? attendance?.period ?? { from: '', to: '' };

  useEffect(() => {
    if (result) resultHeading.current?.focus();
  }, [result]);

  function change(role: Role, input: InputFile) {
    setInputs(previous => ({ ...previous, [role]: input }));
    if (role === 'attendance') setCustomPeriod(null);
    setResult(null);
    setError('');
  }

  function compare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!approval || !attendance) return;
    setError('');
    if (!period.from || !period.to || period.from > period.to) {
      setError('대조할 시작일과 종료일을 확인해 주세요.');
      return;
    }
    if (!approval.rows.length && approval.skipped) {
      setError('휴가 승인 내역을 읽지 못했습니다. 날짜 열과 결재 상태·휴가 종류 이름을 확인해 주세요.');
      return;
    }
    if (!attendance.rows.length && attendance.skipped) {
      setError('근태 파일에서 사번과 날짜를 읽지 못했습니다. 지정한 열과 날짜 형식을 확인해 주세요.');
      return;
    }
    if (attendance.period.from && (period.to < attendance.period.from || period.from > attendance.period.to)) {
      setError('선택한 기간 안에 근태 데이터가 없습니다. 내보낸 기간을 확인해 주세요.');
      return;
    }
    const employeeIds = new Set(attendance.rows.map(row => row.employee));
    if (employeeIds.size && approval.rows.length && !approval.rows.some(row => employeeIds.has(row.employee))) {
      setError('두 파일에서 일치하는 사번이 없습니다. 동일한 대상·사번 형식으로 내보냈는지 확인해 주세요.');
      return;
    }
    try {
      const checked = reconcile(approval.rows, attendance.rows, period);
      setFilter('all');
      setVisible(50);
      setResult({ ...checked, period, skipped: approval.skipped + attendance.skipped });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '두 파일을 대조하지 못했습니다.');
    }
  }

  const shown = result?.findings.filter(finding => filter === 'all' || finding.kind === filter) ?? [];
  const counts = { missing: 0, canceled: 0, half: 0 };
  for (const finding of result?.findings ?? []) counts[finding.kind]++;

  return <div className="leave-audit">
    <Link className="leave-audit-back" to="/hr/assistant"><ArrowLeft size={16} aria-hidden="true" /> AI 업무 도우미</Link>
    <header className="leave-audit-title">
      <div>
        <h1>휴가·근태 대조</h1>
        <p>같은 직원과 기간의 두 파일을 선택하면 확인이 필요한 휴가 반영 오류를 찾습니다.</p>
      </div>
      <span><LockKeyhole size={15} aria-hidden="true" /> 브라우저에서만 처리</span>
    </header>
    <form className="leave-audit-form" onSubmit={compare}>
      <div className="leave-audit-files">
        <ImportCard role="approvals" input={inputs.approvals} onChange={value => change('approvals', value)} />
        <ImportCard role="attendance" input={inputs.attendance} onChange={value => change('attendance', value)} />
      </div>
      {approval && attendance && <fieldset className="leave-audit-period">
        <legend>대조 기간</legend>
        <label>시작일<input aria-label="대조 시작일" type="date" value={period.from} onChange={event => {
          setCustomPeriod({ ...period, from: event.target.value });
          setResult(null);
          setError('');
        }} /></label>
        <label>종료일<input aria-label="대조 종료일" type="date" value={period.to} onChange={event => {
          setCustomPeriod({ ...period, to: event.target.value });
          setResult(null);
          setError('');
        }} /></label>
        <small>근태 파일의 첫 날짜와 마지막 날짜가 기본값입니다.</small>
      </fieldset>}
      <div className="leave-audit-run">
        <p>취소 내역은 승인 파일에 포함하고, 반차는 양쪽 파일에 오전·오후가 표시되게 내보내 주세요.</p>
        <button className="leave-audit-primary" type="submit" disabled={!approval || !attendance}>
          <GitCompareArrows size={18} aria-hidden="true" /> 두 파일 대조
        </button>
      </div>
      {error && <p className="leave-audit-error" role="alert">{error}</p>}
    </form>
    {result ? <section className="leave-audit-results" aria-labelledby="leave-audit-heading">
      <div className="leave-audit-result-header">
        <div>
          <h2 id="leave-audit-heading" ref={resultHeading} tabIndex={-1}>대조 결과 <strong>{result.findings.length.toLocaleString()}건</strong></h2>
          <p>{result.period.from} ~ {result.period.to}</p>
        </div>
        <button className="leave-audit-secondary" type="button" aria-pressed={filter === 'all'} onClick={() => { setFilter('all'); setVisible(50); }}>전체 보기</button>
      </div>
      <div className="leave-audit-categories" aria-label="오류 유형 필터">
        {kinds.map(kind => <button key={kind} type="button" aria-pressed={filter === kind}
          onClick={() => { setFilter(filter === kind ? 'all' : kind); setVisible(50); }}>
          <span>{findingLabels[kind]}</span><strong>{counts[kind].toLocaleString()}</strong>
        </button>)}
      </div>
      <p className="leave-audit-scope">
        여러 날의 휴가는 파일에 근태 행이 있는 날을 대조합니다.
        {result.skipped > 0 && ' 날짜·상태·유형을 읽지 못한 ' + result.skipped.toLocaleString() + '행은 제외했습니다.'}
        {result.unverified > 0 && ' 근무일이나 휴가 시간대를 판정할 수 없는 내역 ' + result.unverified.toLocaleString() + '건은 오류에 포함하지 않았습니다.'}
      </p>
      {shown.length ? <div className="leave-audit-table-wrap">
        <table>
          <thead><tr><th scope="col">오류</th><th scope="col">사번</th><th scope="col">사용일</th><th scope="col">휴가 승인 내역</th><th scope="col">근태 파일</th></tr></thead>
          <tbody>{shown.slice(0, visible).map((finding, index) => <tr key={finding.approvalRow + ':' + finding.day + ':' + index}>
            <td><span className={'leave-audit-kind leave-audit-kind-' + finding.kind}>{findingLabels[finding.kind]}</span></td>
            <td>{finding.employee}</td>
            <td><time dateTime={finding.day}>{finding.day}</time></td>
            <td>{finding.kind === 'canceled' && '취소 · '}{finding.expected}
              <small>{finding.approvalRow}행{finding.request && ' · ' + finding.request}</small></td>
            <td>{finding.recorded}{finding.attendanceRow && <small>{finding.attendanceRow}행</small>}</td>
          </tr>)}</tbody>
        </table>
      </div> : <p className="leave-audit-empty" role="status">
        {result.compared === 0 ? '선택한 기간에 대조할 날짜별 승인·취소 내역이 없습니다.'
          : filter === 'all' ? '대조한 범위에서 세 가지 오류를 찾지 못했습니다.' : '이 유형의 오류가 없습니다.'}
      </p>}
      {shown.length > visible && <button className="leave-audit-secondary" type="button" onClick={() => setVisible(value => value + 50)}>
        50건 더 보기 <ArrowRight size={15} aria-hidden="true" />
      </button>}
    </section> : <section className="leave-audit-criteria" aria-label="찾는 오류">
      {kinds.map(kind => <div key={kind}><strong>{findingLabels[kind]}</strong><span>{descriptions[kind]}</span></div>)}
    </section>}
  </div>;
}
