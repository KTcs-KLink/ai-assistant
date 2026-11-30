import { useEffect, useState, type FormEvent } from 'react';
import { HrError, request } from './api';
import { CAREERS } from './recruitment';
import './recruitment-intake.css';

type ApplicationForm = {
  notice_id: string;
  notice_revision: number;
  criteria_sha256: string;
  required_documents: { requirement_id: string; document_type: string }[];
  max_files: number;
  max_file_bytes: number;
  max_total_bytes: number;
  email: { address: string; subject: string } | null;
  synthetic: true;
};

type Receipt = { receipt_number: string; file_count: number; received_at: string; duplicate: boolean };
const ACCEPT = '.pdf,.docx,.txt,.png,.jpg,.jpeg';
const MIB = 1024 * 1024;

export function RecruitmentIntake({ noticeId }: { noticeId: string }) {
  const [config, setConfig] = useState<ApplicationForm | null>(null);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [problem, setProblem] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    void request<ApplicationForm>(CAREERS + '/' + noticeId + '/application', 'GET', undefined, controller.signal)
      .then(value => {
        if (controller.signal.aborted) return;
        if (value.notice_id !== noticeId || value.synthetic !== true || !Array.isArray(value.required_documents)) {
          throw new Error('지원 공고 기준을 확인하지 못했어요.');
        }
        setConfig(value);
      }).catch(error => {
        if (!controller.signal.aborted) {
          setProblem(error instanceof HrError ? error.message : '지원서 양식을 불러오지 못했어요.');
        }
      });
    return () => controller.abort();
  }, [noticeId]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!config || submitting) return;
    const values = new FormData(event.currentTarget);
    const attachments = [...values.entries()].filter((entry): entry is [string, File] =>
      entry[1] instanceof File && Boolean(entry[1].name));
    const total = attachments.reduce((size, [, file]) => size + file.size, 0);
    if (!attachments.length && config.required_documents.length) {
      setProblem('제출할 파일을 하나 이상 골라 주세요.');
      return;
    }
    if (attachments.length > config.max_files || total > config.max_total_bytes
      || attachments.some(([, file]) => file.size > config.max_file_bytes)) {
      setProblem('파일 개수와 용량 한도를 확인해 주세요.');
      return;
    }
    const body = new FormData();
    body.set('notice_id', config.notice_id);
    body.set('notice_revision', String(config.notice_revision));
    body.set('criteria_sha256', config.criteria_sha256);
    body.set('contact_email', String(values.get('contact_email') ?? ''));
    body.set('confirmed', values.get('confirmed') === 'on' ? 'true' : 'false');
    for (const [requirement, file] of attachments) {
      body.append('requirement_ids', requirement);
      body.append('files', file);
    }
    setSubmitting(true);
    setProblem('');
    try {
      const result = await request<Receipt>(CAREERS + '/applications', 'POST', body, AbortSignal.timeout(90000));
      if (!/^지원-[0-9A-F]{16}$/.test(result.receipt_number) || !Number.isSafeInteger(result.file_count)) {
        throw new Error('접수 번호를 확인하지 못했어요.');
      }
      setReceipt(result);
    } catch (error) {
      setProblem(error instanceof HrError ? error.message : '지원서 제출을 확인하지 못했어요. 다시 시도해 주세요.');
    } finally {
      setSubmitting(false);
    }
  }

  return <section className="recruitment-intake" aria-labelledby="recruitment-application">
    <h2 id="recruitment-application">지원서 제출</h2>
    {receipt ? <div className="recruitment-intake-receipt" role="status">
      <strong>{receipt.duplicate ? '이미 접수된 지원서예요.' : '지원서를 접수했어요.'}</strong>
      <p>접수 번호 <b>{receipt.receipt_number}</b> · 첨부 {receipt.file_count}개</p>
    </div> : config ? <>
      <p>{config.required_documents.length
        ? '제출할 수 있는 서류부터 올려 주세요. 채용 담당자가 공고 기준으로 접수된 서류를 검토합니다.'
        : '이 공고는 필수 서류 없이 지원할 수 있어요.'}</p>
      <form onSubmit={submit} aria-busy={submitting}>
        <label className="recruitment-intake-field">
          회신받을 이메일
          <input name="contact_email" type="email" autoComplete="email" maxLength={254} required disabled={submitting} />
        </label>
        <fieldset disabled={submitting}>
          <legend>제출 서류 <span>· 승인 공고 v{config.notice_revision}</span></legend>
          <p>최대 {config.max_files}개 · 파일당 {config.max_file_bytes / MIB}MB · 전체 {config.max_total_bytes / MIB}MB</p>
          <p>PDF 20쪽 이하, DOCX, UTF-8 TXT, PNG, JPG</p>
          <div className="recruitment-intake-files">
            {[...config.required_documents, {requirement_id: 'OTHER', document_type: '기타 참고서류'}].map(document =>
              <label className="recruitment-intake-field" key={document.requirement_id}>{document.document_type}
                <input type="file" name={document.requirement_id} accept={ACCEPT} multiple />
              </label>)}
          </div>
        </fieldset>
        <label className="recruitment-intake-consent">
          <input name="confirmed" type="checkbox" required disabled={submitting} />
          <span>지원서 접수, 서류 판독 및 채용 담당자의 검토를 위해 이메일과 첨부 파일을 저장하는 데 동의합니다.
            시연에서는 가상의 이메일과 서류를 사용해 주세요.</span>
        </label>
        <button type="submit" disabled={submitting}>{submitting ? '지원서 접수 중…' : '지원서 제출'}</button>
      </form>
      {config.email && <details className="recruitment-intake-email">
        <summary>이메일로 지원하는 방법</summary>
        <p>공고를 연결할 수 있도록 아래 제목을 유지하고, 각 첨부에 서류명을 붙여 주세요.</p>
        <a href={'mailto:' + config.email.address.split('@').map(encodeURIComponent).join('@')
          + '?subject=' + encodeURIComponent(config.email.subject)}>{config.email.address}로 이메일 작성</a>
        <p className="recruitment-intake-code">{config.email.subject}</p>
      </details>}
    </> : !problem && <p role="status">지원서 양식을 불러오고 있어요.</p>}
    {problem && <p className="recruitment-intake-error" role="alert">{problem}</p>}
  </section>;
}
