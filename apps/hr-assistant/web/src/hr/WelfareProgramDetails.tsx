import type { FormEvent } from 'react';
import { ArrowRight, BookOpen, Download } from 'lucide-react';
import { Link } from 'react-router-dom';
import type { HrBenefit } from './api';
import { workSource, type WelfareGroup } from './employeeWork';

export type WelfareProgram = WelfareGroup['programs'][number];
type WelfareCheck = HrBenefit['checks'][number];
const checkLabels = { pass: '부합', unknown: '미확인', fail: '차이 있음' };

function ReferenceDraft({ card, program }: { card: HrBenefit; program: WelfareProgram }) {
  const title = program.title + (program.request_mode === 'inquiry' ? ' 문의 초안' : ' 신청 초안');

  function download(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const sections = [
      title, '신청·문의 내용', String(form.get('request') ?? ''),
      '확인한 증빙과 남은 항목', String(form.get('evidence') ?? ''),
      '근거', ...(card.sources ?? [card.source]).map(source => source.section),
    ];
    const url = URL.createObjectURL(new Blob([sections.join('\n\n')], { type: 'text/plain;charset=utf-8' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = title + '.txt';
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return <details className="welfare-disclosure">
    <summary>{program.action_label}</summary>
    <form className="employee-work-form" aria-label={title} onSubmit={download}>
      <label>신청·문의 내용<textarea name="request" rows={3} maxLength={2000} /></label>
      <label>확인한 증빙과 남은 항목<textarea name="evidence" rows={3} maxLength={2000} /></label>
      <p>제도명과 근거가 초안에 포함됩니다. 사내 제출에는 공식 양식과 접수 경로 확인이 필요합니다.</p>
      <button className="welfare-button welfare-primary" type="submit">
        <Download size={16} aria-hidden="true" />초안 내려받기
      </button>
    </form>
  </details>;
}

function ConditionRow({ check }: { check: WelfareCheck }) {
  return <div>
    <dt>{check.id === 'company' ? '한전 원문의 소속 범위' : check.label}</dt>
    <dd><span className="welfare-status" data-status={check.state}>{checkLabels[check.state]}</span></dd>
  </div>;
}

export function WelfareProgramDetails({ card, program, personal, referenceOnly }: {
  card: HrBenefit;
  program: WelfareProgram;
  personal: boolean;
  referenceOnly: boolean;
}) {
  const companyCheck = card.checks.find(check => check.id === 'company');
  return <div className="welfare-detail">
    <section aria-label="내 조건 확인">
      <h3>내 조건 확인</h3>
      <dl className="welfare-checks">
        {card.checks.filter(check => check.id !== 'company').map(check => <ConditionRow key={check.id} check={check} />)}
      </dl>
    </section>
    {card.exceptions.length > 0 && <details className="welfare-disclosure">
      <summary>신청 전에 확인할 항목</summary>
      <ul>{card.exceptions.map(item => <li key={item}>{item}</li>)}</ul>
    </details>}
    <section className="welfare-sources" aria-label="근거 및 출처">
      <h3><BookOpen size={17} aria-hidden="true" />근거 및 출처</h3>
      <p>회사 적용 여부와 접수 방법은 담당 부서에서 확인해 주세요.</p>
      {companyCheck && <dl className="welfare-checks welfare-scope-check"><ConditionRow check={companyCheck} /></dl>}
      {(card.sources ?? [card.source]).map(source => {
        const path = workSource(source.path ?? null);
        return <details className="welfare-disclosure" key={source.id}>
          <summary>{source.section}</summary>
          <blockquote>{source.quote}</blockquote>
          {path && <a href={path} target="_blank" rel="noreferrer">조문 데이터 열기</a>}
        </details>;
      })}
    </section>
    {personal && <Link className="welfare-button welfare-primary" to="/hr/assistant"
      state={{ draftQuestion: program.prompt }}>
      {program.action_label}<ArrowRight size={16} aria-hidden="true" />
    </Link>}
    {referenceOnly && <ReferenceDraft card={card} program={program} />}
  </div>;
}
