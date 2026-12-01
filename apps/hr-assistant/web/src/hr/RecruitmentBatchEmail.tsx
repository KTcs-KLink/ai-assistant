import { useEffect, useRef, useState, type FormEvent } from 'react';
import { HrError } from './api';
import {
  BATCH_PREVIEW_LABELS, BATCH_SEND_LABELS, batchMailChunks, isBatchMailAddress, previewBatchMail, sendBatchMail,
  type BatchMailEntry, type BatchMailOutcome, type BatchMailPreviewRow,
} from './recruitmentBatchMailApi';
import type { RecruitmentCriteria } from './recruitmentReview';

export function RecruitmentBatchEmail({criteria, ids, disabled, close, onBusyChange}: {
  criteria: RecruitmentCriteria; ids: string[]; disabled: boolean; close: () => void; onBusyChange: (busy: boolean) => void;
}) {
  const [previews, setPreviews] = useState<BatchMailPreviewRow[]>([]);
  const [addresses, setAddresses] = useState<Record<string, string>>({});
  const [excluded, setExcluded] = useState<ReadonlySet<string>>(new Set());
  const [confirmed, setConfirmed] = useState(false);
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [completed, setCompleted] = useState(false);
  const [outcomes, setOutcomes] = useState<BatchMailOutcome[]>([]);
  const [error, setError] = useState('');
  const [refresh, setRefresh] = useState(0);
  const sendingController = useRef<AbortController | null>(null);
  useEffect(() => () => {
    if (sendingController.current) {
      sendingController.current.abort();
      onBusyChange(false);
    }
  }, [onBusyChange]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setPreviews([]);
    setConfirmed(false);
    setCompleted(false);
    setOutcomes([]);
    setError('');
    async function load() {
      try {
        const rows: BatchMailPreviewRow[] = [];
        for (const chunk of batchMailChunks(ids)) {
          const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(90000)]);
          rows.push(...await previewBatchMail(criteria, chunk, signal));
        }
        if (controller.signal.aborted) return;
        setAddresses(previous => Object.fromEntries(rows.map(row =>
          [row.application_id, row.recipient_hint ?? previous[row.application_id] ?? ''])));
        setPreviews(rows);
      } catch (reason) {
        if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : '메일을 미리 보지 못했어요.');
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }
    void load();
    return () => controller.abort();
  }, [criteria, ids, refresh]);

  const ready = previews.filter(row => row.status === 'ready');
  const included = ready.filter(row => !excluded.has(row.application_id));
  const configured = ready.every(row => row.draft?.sender);
  const addressesValid = included.every(row => isBatchMailAddress(addresses[row.application_id] ?? ''));
  const canSend = !disabled && !loading && !sending && !completed && !error && included.length > 0
    && configured && addressesValid && confirmed;
  const accepted = outcomes.filter(row => row.status === 'accepted').length;
  const alreadySent = outcomes.filter(row => row.status === 'already_sent').length;
  const outcomeById = new Map(outcomes.map(row => [row.application_id, row]));

  function changeInclusion(id: string, include: boolean) {
    setExcluded(previous => {
      const next = new Set(previous);
      if (include) next.delete(id);
      else next.add(id);
      return next;
    });
    setConfirmed(false);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canSend || sendingController.current) return;
    const entries: BatchMailEntry[] = [];
    for (const row of included) {
      if (!row.input_fingerprint || !row.draft) return;
      entries.push({application_id: row.application_id, input_fingerprint: row.input_fingerprint,
        draft_sha256: row.draft.draft_sha256, recipient: addresses[row.application_id].trim()});
    }
    const controller = new AbortController();
    sendingController.current = controller;
    setSending(true);
    onBusyChange(true);
    let finished = 0;
    try {
      for (const chunk of batchMailChunks(entries)) {
        const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(240000)]);
        let batch: BatchMailOutcome[];
        try {
          batch = await sendBatchMail(criteria, chunk, signal);
        } catch (reason) {
          if (controller.signal.aborted) return;
          const rejected = reason instanceof HrError && [400, 401, 403, 404, 409, 413, 422, 429].includes(reason.status);
          setOutcomes(previous => [...previous,
            ...chunk.map(entry => ({application_id: entry.application_id, recipient: entry.recipient,
              status: rejected ? 'not_attempted' as const : 'unknown' as const})),
            ...entries.slice(finished + chunk.length).map(entry => (
              {application_id: entry.application_id, recipient: entry.recipient, status: 'not_attempted' as const}
            )),
          ]);
          setError(rejected ? reason.message : '발송 응답을 받지 못했어요. 다시 미리보기에서 현재 기록을 확인해 주세요.');
          break;
        }
        if (controller.signal.aborted) return;
        finished += chunk.length;
        setOutcomes(previous => [...previous, ...batch]);
      }
    } finally {
      sendingController.current = null;
      if (!controller.signal.aborted) {
        setCompleted(true);
        setSending(false);
        setConfirmed(false);
        onBusyChange(false);
      }
    }
  }

  return <section className="rr-batch-mail" aria-label="보완 메일 일괄 발송">
    <div className="rr-batch-toolbar">
      <div><h5>보완 메일 미리보기</h5><p>{criteria.title} · 승인 v{criteria.notice_revision} · 선택 {ids.length}명</p></div>
      <button type="button" disabled={disabled || sending} onClick={close}>미리보기 닫기</button>
    </div>
    {loading && <p role="status">지원자별 미제출 서류를 확인하고 있어요.</p>}
    {error && <p className="rr-error" role="alert">{error}</p>}
    {sending && <p role="status">보완 메일 발송 중 · 결과 확인 {outcomes.length}/{included.length}건</p>}
    {completed && <p role="status">메일 서버 발송 완료 {accepted}건 · 이미 발송 {alreadySent}건 · 제외 또는 확인 {outcomes.length - accepted - alreadySent}건</p>}
    {!!ready.length && !configured && <p className="rr-note">메일 발송 서버가 연결되면 보낼 수 있어요.</p>}
    {!loading && previews.length > 0 && ready.length === 0 && <p>현재 새로 보낼 수 있는 보완 메일이 없어요.</p>}
    {previews.length > 0 && <form onSubmit={event => void submit(event)}>
      <ul className="rr-batch-previews">
        {previews.map(row => {
          const outcome = outcomeById.get(row.application_id);
          const include = !excluded.has(row.application_id);
          const address = addresses[row.application_id] ?? '';
          const editable = row.status === 'ready' && !completed;
          return <li key={row.application_id}>
            <div className="rr-batch-toolbar">
              <strong>{row.candidate_reference}</strong>
              <small>{outcome ? BATCH_SEND_LABELS[outcome.status] : include ? BATCH_PREVIEW_LABELS[row.status] : '발송 제외'}</small>
            </div>
            {row.draft && <>
              <p>요청할 서류 {row.draft.missing_documents.map(doc => doc.document_type).join(', ')}</p>
              <details>
                <summary>메일 제목과 본문 보기</summary>
                <strong>{row.draft.subject}</strong>
                <p className="rr-mail-body">{row.draft.body}</p>
                {row.draft.reply_to && <small>회신 주소 {row.draft.reply_to}</small>}
              </details>
            </>}
            {editable ? <>
              <label className="rr-check"><input type="checkbox" checked={include} disabled={disabled || sending}
                aria-label={row.candidate_reference + ' 발송에 포함'}
                onChange={event => changeInclusion(row.application_id, event.target.checked)} />발송에 포함</label>
              <label>수신 이메일
                <input type="email" autoComplete="off" maxLength={254} required={include}
                  aria-label={row.candidate_reference + ' 수신 이메일'} value={address}
                  disabled={disabled || sending || !include}
                  onChange={event => {
                    setAddresses(previous => ({...previous, [row.application_id]: event.target.value}));
                    setConfirmed(false);
                  }} />
              </label>
            </> : (outcome?.recipient || row.recipient_hint) && <p>수신 이메일 {outcome?.recipient ?? row.recipient_hint}</p>}
          </li>;
        })}
      </ul>
      {included.length > 0 && !completed && <>
        {!addressesValid && <p className="rr-note">발송에 포함된 지원자의 이메일 주소를 모두 입력해 주세요.</p>}
        <label className="rr-check"><input type="checkbox" checked={confirmed} disabled={disabled || sending || !configured || !addressesValid}
          onChange={event => setConfirmed(event.target.checked)} />지원자별 수신 주소와 요청 서류를 확인했습니다.</label>
        <button type="submit" disabled={!canSend}>보완 메일 {included.length}건 발송</button>
      </>}
    </form>}
    {!loading && !sending && (completed || error) &&
      <button type="button" disabled={disabled} onClick={() => setRefresh(value => value + 1)}>발송 대상과 기록 다시 확인</button>}
  </section>;
}
