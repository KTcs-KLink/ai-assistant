import { useEffect, useRef, useState } from 'react';
import { getQualificationEvidence, REVIEW,
  type QualificationRule, type QualificationScore, type RecruitmentCriteria } from './recruitmentReview';

const POINTS = {supported: '충족 근거', contradicted: '0점 반영 · 기준 차이', needs_review: '확인 대기'};
const pointFormat = new Intl.NumberFormat('ko-KR', {maximumFractionDigits: 2});

function displayPoints(value: number) {
  const approximate = Math.round(value * 100) / 100 !== value;
  return (approximate ? '약 ' : '') + pointFormat.format(value) + '점';
}
type Load = Awaited<ReturnType<typeof getQualificationEvidence>>;

export function RecruitmentQualificationDetails({id, applicationId, candidate, criteria, score, rules, onClose}: {
  id: string;
  applicationId: string;
  candidate: string;
  criteria: RecruitmentCriteria;
  score: QualificationScore;
  rules: QualificationRule[];
  onClose: () => void;
}) {
  const [result, setResult] = useState<Load | null>(null);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => { heading.current?.focus(); }, []);
  useEffect(() => {
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(30000)]);
    setError('');
    setResult(null);
    void getQualificationEvidence(criteria, applicationId, score, signal).then(value => {
      if (!controller.signal.aborted) setResult(value);
    }).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : '지원요건 근거를 불러오지 못했어요.');
    });
    return () => controller.abort();
  }, [applicationId, criteria, retry, score]);

  return <section id={id} className="rr-qualification-detail" aria-label={candidate + ' 지원요건 근거'}>
    <header>
      <div>
        <h5 tabIndex={-1} ref={heading}>{candidate} 지원요건 근거</h5>
        <p className="rr-note">{criteria.title} · 승인 v{criteria.notice_revision}</p>
      </div>
      <button type="button" onClick={onClose}>근거 닫기</button>
    </header>
    {!result && !error && <p role="status" className="rr-note">제출서류에서 근거를 확인하고 있어요.</p>}
    {error && <>
      <p role="alert" className="rr-error">{error}</p>
      <button type="button" onClick={() => setRetry(value => value + 1)}>근거 다시 불러오기</button>
    </>}
    {result && <ul>
      {rules.map((rule, index) => {
        const check = result.checks[index];
        const points = displayPoints(100 * check.weight / result.weight_total);
        return <li key={rule.rule_id}>
          <div className="rr-qualification-item">
            <strong>{rule.text}</strong>
            <small>배점 {points}</small>
            <span className={'rr-state rr-' + check.state}>
              {check.state === 'supported' ? points + ' 반영 · ' : ''}{POINTS[check.state]}
            </span>
          </div>
          <p>{check.reason}</p>
          {check.evidence.map(item => {
            const name = criteria.required_documents.find(doc => doc.requirement_id === item.requirement_id)?.document_type ?? '참고 서류';
            return <div key={item.document_id + ':' + item.quote_sha256}>
              <blockquote>{item.quote}</blockquote>
              <div className="rr-qualification-source">
                <small>{name} · {item.page === null ? item.location : item.page + '쪽'}</small>
                <a href={REVIEW + '/documents/' + item.document_id + '/original'}>원본 서류 받기</a>
              </div>
            </div>;
          })}
        </li>;
      })}
    </ul>}
  </section>;
}
