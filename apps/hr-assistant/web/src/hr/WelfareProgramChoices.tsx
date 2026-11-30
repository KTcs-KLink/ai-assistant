import type { WelfareGroup } from './employeeWork';

export function WelfareProgramChoices({ groups, disabled, send }: {
  groups: WelfareGroup[]; disabled: boolean; send: (question: string) => void;
}) {
  return <section aria-label="복지 분야별 선택">
    <h4>필요한 복지 분야를 선택하세요</h4>
    <p>같은 목적의 제도는 한 분야로 묶었습니다. 세부 기준이 확인되지 않은 제도는 문의서를 작성합니다.</p>
    {groups.map(group => <details className="chat-rule-basis" key={group.id}>
      <summary>{group.title}{group.programs.length > 1 ? ` · ${group.programs.length}개 유형` : ''}</summary>
      <div className="employee-work-actions">{group.programs.map(program => <button type="button"
        className="employee-work-button" disabled={disabled} key={program.id} onClick={() => send(program.prompt)}>
        {program.title} · {program.action_label}
      </button>)}</div>
    </details>)}
  </section>;
}
