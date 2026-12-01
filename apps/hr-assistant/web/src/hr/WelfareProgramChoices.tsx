import type { WelfareGroup } from './employeeWork';

export function WelfareProgramChoices({ groups, disabled, send }: {
  groups: WelfareGroup[]; disabled: boolean; send: (question: string) => void;
}) {
  return <section aria-label="복지 서식 작성">
    <h4>복지 서식 작성</h4>
    {groups.map(group => <details className="chat-rule-basis" key={group.id}>
      <summary>{group.title}{group.programs.length > 1 ? ` · ${group.programs.length}개 유형` : ''}</summary>
      <div className="employee-work-actions">{group.programs.map(program => <button type="button"
        className="employee-work-button" disabled={disabled} key={program.id} onClick={() => send(program.prompt)}>
        {program.title} · {program.action_label}
      </button>)}</div>
    </details>)}
  </section>;
}
