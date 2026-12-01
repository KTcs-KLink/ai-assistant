import { useEffect, useId, useRef, useState } from 'react';
import {
  getRecruitmentTriage, INTAKE_CHANNELS, QUALIFICATION_LABELS, TRIAGE_LABELS, type QualificationGroup, type RecruitmentCriteria, type RecruitmentTriageResult,
  type RecruitmentTriageRow, type TriageQueue,
} from './recruitmentReview';
import { RecruitmentBatchEmail } from './RecruitmentBatchEmail';
import { RecruitmentQualificationDetails } from './RecruitmentQualificationDetails';
import { RecruitmentQualificationWeights } from './RecruitmentQualificationWeights';

const PAGE_SIZE = 10;
const QUEUES = Object.keys(TRIAGE_LABELS) as TriageQueue[];
const GROUPS = Object.keys(QUALIFICATION_LABELS) as QualificationGroup[];
const CRITERION_LABELS = {supported: '충족 근거 있음', contradicted: '반대 근거 있음', needs_review: '확인 필요'};
const REVIEW_LABELS = {not_started: '상세 검토 전', pending: '담당자 확인 대기', reviewed: '담당자 확인 기록됨', stale: '상세 검토 갱신 필요'};
const localTime = new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', timeStyle: 'medium' });
type LoadState = {state: 'idle' | 'loading'} | {state: 'error'; message: string}
  | {state: 'loaded'; key: string; result: RecruitmentTriageResult};

function snapshotKey(criteria: RecruitmentCriteria) {
  return criteria.notice_id + ':' + criteria.notice_revision;
}

function TriageRow({row, criteria, disabled, open, selection, evidence}: {
  row: RecruitmentTriageRow; criteria: RecruitmentCriteria; disabled: boolean; open: (id: string) => void;
  selection?: {checked: boolean; toggle: (checked: boolean) => void};
  evidence: {expanded: boolean; panelId: string; toggle: () => void};
}) {
  const required = row.document_checks.length;
  const needsAssignment = row.queue === 'assignment_check';
  const received = row.document_checks.filter(check => check.state !== 'missing').length;
  const readable = row.document_checks.filter(check => check.state === 'received').length;
  const name = (id: string) => criteria.required_documents.find(doc => doc.requirement_id === id)?.document_type;
  const missing = row.document_checks.filter(check => check.state === 'missing').map(check => name(check.requirement_id));
  const reading = row.document_checks.filter(check => check.state === 'partial' || check.state === 'unreadable')
    .map(check => name(check.requirement_id) + (check.state === 'partial' ? ' (일부)' : ' (실패)'));
  const fit = row.qualification;
  const fitGroup = fit?.group ?? 'record_check';
  const supported = fit?.checks.filter(check => check.state === 'supported').length ?? 0;
  const pending = fit?.checks.filter(check => check.state === 'needs_review').length ?? 0;
  const points = fit?.score == null ? (fitGroup === 'not_applicable' ? '해당 없음' : '산정 보류')
    : (fit.score === fit.maximum_score ? fit.score + '점' : fit.score + '–' + fit.maximum_score + '점');

  return <tr>
    {selection && <td className="rr-mail-selection"><input type="checkbox" checked={selection.checked}
      disabled={disabled} aria-label={row.candidate_reference + ' 보완 메일 선택'}
      onChange={event => selection.toggle(event.target.checked)} /></td>}
    <th scope="row">
      <strong>{row.candidate_reference}</strong>
      {row.receipt && <small>{INTAKE_CHANNELS[row.receipt.channel]}</small>}
      {row.review_status && <small>{REVIEW_LABELS[row.review_status]}</small>}
    </th>
    <td>
      <strong>{row.readiness_score === null ? '—' : row.readiness_score + '점'}</strong>
      {row.readiness_score !== null
        ? <small>접수 {received}/{required} · 판독 {readable}/{required}</small>
        : <small>{needsAssignment ? '서류 종류 확인 후 산정' : row.issue ? '기록 확인 필요' : '필수서류 없음'}</small>}
    </td>
    <td className="rr-qualification-cell">
      <strong>{points}</strong>
      <span className={'rr-queue rr-qualification-' + fitGroup}>{QUALIFICATION_LABELS[fitGroup]}</span>
      {fit && fit.checks.length > 0 && <>
        <small>충족 {supported}/{fit.checks.length} · 대기 {pending}</small>
        <button type="button" disabled={disabled} aria-expanded={evidence.expanded}
          aria-controls={evidence.expanded ? evidence.panelId : undefined}
          aria-label={row.candidate_reference + ' 지원요건 근거 보기'} onClick={evidence.toggle}>근거 보기</button>
      </>}
    </td>
    <td>
      <span className={'rr-queue rr-queue-' + row.queue}>{TRIAGE_LABELS[row.queue]}</span>
      {row.issue && <p>{row.issue}</p>}
      {needsAssignment && <p>종류 미확인 첨부 {row.unassigned_documents}개</p>}
      {!needsAssignment && missing.length > 0 && <p>미제출 {missing.join(', ')}</p>}
      {reading.length > 0 && <p>판독 확인 {reading.join(', ')}</p>}
      {row.criterion_checks.length > 0 && <details>
        <summary>공고 요건 전체 보기</summary>
        <ul>{row.criterion_checks.map(check => <li key={check.criterion_id}>
          {criteria.requirements.find(criterion => criterion.criterion_id === check.criterion_id)?.text}
          {' · '}{CRITERION_LABELS[check.state]}
        </li>)}</ul>
      </details>}
    </td>
    <td>{!row.issue && <button type="button" disabled={disabled} aria-label={row.candidate_reference + ' 상세 검토 열기'}
      onClick={() => open(row.application_id)}>상세 열기</button>}</td>
  </tr>;
}

export function RecruitmentTriage({criteria: candidates, active, disabled, revision, open, onBatchBusyChange}: {
  criteria: RecruitmentCriteria[]; active: boolean; disabled: boolean; revision: number; open: (id: string) => void;
  onBatchBusyChange: (busy: boolean) => void;
}) {
  const available = candidates.filter(criterion => criterion.documents_confirmed);
  const [selection, setSelection] = useState<string | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [filter, setFilter] = useState<TriageQueue | 'all'>('all');
  const [fitFilter, setFitFilter] = useState<QualificationGroup | 'all'>('all');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(0);
  const [state, setState] = useState<LoadState>({state: 'idle'});
  const [mailSelected, setMailSelected] = useState(new Set<string>());
  const [mailPreview, setMailPreview] = useState<{key: string; ids: string[]} | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [weightEditKey, setWeightEditKey] = useState<string | null>(null);
  const panelId = useId();
  const lastResult = useRef<{key: string; result: RecruitmentTriageResult} | null>(null);
  const selected = selection === null && available.length === 1 ? available[0]
    : available.find(criterion => snapshotKey(criterion) === selection);
  const requestKey = selected?.criteria_sha256 + ':' + revision + ':' + refresh;

  useEffect(() => {
    if (!active || !selected) return;
    if (lastResult.current?.key === requestKey) {
      setState({state: 'loaded', ...lastResult.current});
      return;
    }
    const controller = new AbortController();
    setState({state: 'loading'});
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(90000)]);
    void getRecruitmentTriage(selected, signal).then(result => {
      if (!controller.signal.aborted) {
        lastResult.current = {key: requestKey, result};
        setState({state: 'loaded', key: requestKey, result});
      }
    }).catch(error => {
      if (!controller.signal.aborted) {
        setState({state: 'error', message: error instanceof Error ? error.message : '서류 분류를 완료하지 못했어요.'});
      }
    });
    return () => controller.abort();
  }, [active, selected, requestKey]);

  const result = state.state === 'loaded' && selected && state.key === requestKey
    ? state.result : null;
  const visible = result?.rows.filter(row => (filter === 'all' || filter === row.queue)
    && (fitFilter === 'all' || fitFilter === (row.qualification?.group ?? 'record_check'))
    && row.candidate_reference.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase())) ?? [];
  const mailMode = filter === 'missing_documents';
  const mailIds = result?.rows.filter(row => row.queue === 'missing_documents' && mailSelected.has(row.application_id))
    .map(row => row.application_id) ?? [];
  const visibleSelected = visible.length > 0 && visible.every(row => mailSelected.has(row.application_id));
  const previewIds = mailPreview?.key === requestKey ? mailPreview.ids : null;
  const editingWeights = weightEditKey === requestKey;
  const controlsDisabled = disabled || previewIds !== null || editingWeights;
  const pageCount = Math.max(1, Math.ceil(visible.length / PAGE_SIZE));
  const visiblePage = Math.min(page, pageCount - 1);

  function selectMail(ids: string[], checked: boolean) {
    setMailSelected(current => {
      const next = new Set(current);
      for (const id of ids) {
        if (checked) next.add(id);
        else next.delete(id);
      }
      return next;
    });
  }
  function changeFilter(value: TriageQueue | 'all') {
    setFilter(value);
    setPage(0);
    setExpanded(null);
    if (value !== 'missing_documents') setMailSelected(new Set());
  }

  return <section className="rr-triage" aria-label="지원서 일괄 분류">
    <h4>지원서 일괄 분류</h4>
    <p>공고 버전을 선택하면 연결된 지원서를 분류해요.</p>
    <div className="rr-triage-controls">
      <label>분류할 승인 공고
        <select value={selected ? snapshotKey(selected) : ''} disabled={controlsDisabled}
          onChange={event => {
            setSelection(event.target.value);
            setState({state: 'idle'});
            setFilter('all'); setFitFilter('all'); setSearch(''); setPage(0); setExpanded(null);
            setMailSelected(new Set()); setMailPreview(null);
          }}>
          <option value="">공고 버전을 선택해 주세요</option>
          {available.map(criterion => <option key={snapshotKey(criterion)} value={snapshotKey(criterion)}>
            {criterion.title} · 승인 v{criterion.notice_revision}
          </option>)}
        </select>
      </label>
      <button type="button" disabled={controlsDisabled || !selected || state.state === 'loading'}
        onClick={() => setRefresh(value => value + 1)}>다시 분류</button>
      {!!result?.qualification_rules.length && <button type="button" disabled={controlsDisabled} onClick={() => {
        setExpanded(null);
        setWeightEditKey(requestKey);
      }}>항목 배점 설정</button>}
    </div>
    {available.length === 0 && <p className="rr-note">필수서류 기준이 확정된 승인 공고가 있어야 분류할 수 있어요.</p>}
    {selected && state.state === 'loading' && <p role="status">서류 상태와 공고 요건의 근거를 확인하고 있어요.</p>}
    {selected && state.state === 'error' && <p className="rr-error" role="alert">{state.message}</p>}
    {result && <>
      <p className="rr-note">서류 준비 점수는 접수와 판독을 반영해요. 지원요건 점수는 {result.qualification_weights.points
        ? '이 공고에 저장한 항목별 배점' : '동일 배점'}으로 계산하며, 확인 대기 배점에 따라 점수 범위를 표시해요.</p>
      {editingWeights && <RecruitmentQualificationWeights result={result} disabled={disabled}
        close={() => setWeightEditKey(null)} saved={() => {
          setWeightEditKey(null);
          setRefresh(value => value + 1);
        }} />}
      <p role="status">지원서 {result.rows.length}건 · 분류 시각 {localTime.format(new Date(result.checked_at))}</p>
      {result.rows.length === 0 ? <p>이 공고 버전에 등록된 지원서가 없어요.</p> : <>
        <div className="rr-triage-controls">
          <label>분류 상태
            <select value={filter} disabled={controlsDisabled}
              onChange={event => changeFilter(event.target.value as TriageQueue | 'all')}>
              <option value="all">전체 ({result.rows.length})</option>
              {QUEUES.map(queue => <option value={queue} key={queue}>
                {TRIAGE_LABELS[queue]} ({result.rows.filter(row => row.queue === queue).length})
              </option>)}
            </select>
          </label>
          <label>지원요건 분류
            <select value={fitFilter} disabled={controlsDisabled} onChange={event => {
              setFitFilter(event.target.value as QualificationGroup | 'all');
              setPage(0); setExpanded(null); setMailSelected(new Set());
            }}>
              <option value="all">전체 ({result.rows.length})</option>
              {GROUPS.map(group => <option value={group} key={group}>
                {QUALIFICATION_LABELS[group]} ({result.rows.filter(row => (row.qualification?.group ?? 'record_check') === group).length})
              </option>)}
            </select>
          </label>
          <label>지원자 번호 검색
            <input type="search" value={search} disabled={controlsDisabled} maxLength={60}
              onChange={event => { setSearch(event.target.value); setPage(0); }} />
          </label>
          {!mailMode && result.rows.some(row => row.queue === 'missing_documents') &&
            <button type="button" disabled={controlsDisabled}
              onClick={() => { setFitFilter('all'); changeFilter('missing_documents'); }}>서류 보완 메일</button>}
        </div>
        {mailMode && <div className="rr-batch-toolbar" role="group" aria-label="보완 메일 대상">
          <button type="button" disabled={controlsDisabled || visible.length === 0}
            onClick={() => selectMail(visible.map(row => row.application_id), !visibleSelected)}>
            {visibleSelected ? '검색 결과 선택 해제' : '검색 결과 모두 선택'} ({visible.length})
          </button>
          <button type="button" disabled={controlsDisabled || mailIds.length === 0}
            onClick={() => setMailPreview({key: requestKey, ids: mailIds})}>보완 메일 미리보기</button>
          <span role="status">{mailIds.length}명 선택</span>
        </div>}
        {previewIds && <RecruitmentBatchEmail criteria={result.criteria} ids={previewIds} disabled={disabled}
          close={() => setMailPreview(null)} onBusyChange={onBatchBusyChange} />}
        {visible.length === 0 ? <p>선택한 조건에 해당하는 지원서가 없어요.</p> : <>
          <div className="rr-triage-table" role="region" aria-label="분류 표" tabIndex={0}>
            <table aria-label="지원서 분류 결과">
              <thead><tr>{mailMode && <th className="rr-mail-selection" scope="col">선택</th>}
                <th scope="col">지원자 번호</th><th scope="col">서류 준비 점수</th>
                <th scope="col">지원요건 점수</th><th scope="col">분류와 확인할 항목</th><th scope="col">지원서</th></tr></thead>
              <tbody>{visible.slice(visiblePage * PAGE_SIZE, (visiblePage + 1) * PAGE_SIZE).map(row => {
                const show = row.application_id === expanded;
                return <TriageEntry key={row.application_id} row={row} rules={result.qualification_rules}
                  criteria={result.criteria} disabled={controlsDisabled} open={open} expanded={show} span={mailMode ? 6 : 5}
                  panelId={panelId} toggle={() => setExpanded(show ? null : row.application_id)}
                  selection={mailMode ? {checked: mailSelected.has(row.application_id),
                    toggle: checked => selectMail([row.application_id], checked)} : undefined} />;
              })}</tbody>
            </table>
          </div>
          {pageCount > 1 && <div className="rr-triage-pages" aria-label="분류 결과 페이지">
            <button type="button" disabled={controlsDisabled || visiblePage === 0} onClick={() => setPage(visiblePage - 1)}>이전</button>
            <span>{visiblePage + 1} / {pageCount}쪽 · {visible.length}건</span>
            <button type="button" disabled={controlsDisabled || visiblePage === pageCount - 1} onClick={() => setPage(visiblePage + 1)}>다음</button>
          </div>}
        </>}
      </>}
    </>}
  </section>;
}

function TriageEntry({row, rules, expanded, span, panelId, toggle, ...props}: Omit<Parameters<typeof TriageRow>[0], 'evidence'> & {
  rules: RecruitmentTriageResult['qualification_rules']; expanded: boolean; span: number; panelId: string; toggle: () => void;
}) {
  return <>
    <TriageRow row={row} {...props} evidence={{expanded, panelId, toggle}} />
    {expanded && row.qualification && <tr className="rr-qualification-evidence-row"><td colSpan={span}>
      <RecruitmentQualificationDetails key={row.qualification.input_fingerprint} id={panelId}
        criteria={props.criteria} applicationId={row.application_id} candidate={row.candidate_reference}
        score={row.qualification} rules={rules} onClose={toggle} />
    </td></tr>}
  </>;
}
