import { useState, type FormEvent } from 'react';
import { control, useControl } from '../operations';
import { RECRUITMENT_TEMPLATES, type RecruitmentTemplate } from '../recruitment';
import { QueryError } from './ui';

export function RecruitmentTemplates() {
  const [open,setOpen] = useState(false);
  const [code,setCode] = useState('');
  const [name,setName] = useState('');
  const [html,setHtml] = useState('');
  const [mappingText,setMappingText] = useState('');
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [saved,setSaved] = useState<RecruitmentTemplate>();
  const versions = useControl<{items:RecruitmentTemplate[]}>(RECRUITMENT_TEMPLATES,open);

  async function readFile(file: File | undefined) {
    if (!file) return;
    setError('');
    try {
      if (file.size > 320000) throw new Error('8만 자 이내의 HTML 양식을 선택해 주세요.');
      const contents = await file.text();
      if (contents.length > 80000) throw new Error('8만 자 이내의 HTML 양식을 선택해 주세요.');
      setHtml(contents);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'HTML 파일을 열지 못했어요.');
    }
  }

  async function register(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError('');
    setSaved(undefined);
    try {
      const mapping: Record<string,string> = {};
      for (const line of mappingText.split('\n').map(value => value.trim()).filter(Boolean)) {
        const match = /^\{\{([A-Za-z][A-Za-z0-9]*)\}\}\s*=\s*(\S.*)$/.exec(line);
        if (!match || Object.hasOwn(mapping,match[1])) throw new Error('한 줄에 {{title}} = 원본 공고 제목 형식으로 적어 주세요.');
        mapping[match[1]] = match[2];
      }
      const result = await control<RecruitmentTemplate>(RECRUITMENT_TEMPLATES,'POST',{code:code.trim(),name:name.trim(),html,mapping});
      setSaved(result);
      versions.refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '서식을 등록하지 못했어요.');
    } finally {
      setBusy(false);
    }
  }

  return <details className="recruitment-template-admin" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>채용공고 서식 관리</summary>
    <QueryError error={versions.error} retry={versions.refresh}/>
    <form className="recruitment-editor" onSubmit={register} aria-label="HTML 채용공고 서식 등록">
      <div className="recruitment-fields">
        <label><span>서식 코드</span><input value={code} onChange={event => setCode(event.target.value)}
          required pattern="[a-z0-9][a-z0-9_\-]{1,31}" placeholder="ktcs-hr" maxLength={32}/></label>
        <label><span>서식 이름</span><input value={name} onChange={event => setName(event.target.value)} required maxLength={80}/></label>
        <label className="recruitment-field-wide"><span>HTML 파일</span><input type="file" accept="text/html,.html,.htm"
          disabled={busy} onChange={event => void readFile(event.target.files?.[0])}/></label>
        <label className="recruitment-field-wide"><span>양식 HTML</span><textarea value={html} onChange={event => setHtml(event.target.value)}
          required rows={7} maxLength={80000} spellCheck={false}/></label>
        <label className="recruitment-field-wide"><span>기존 문구 매핑</span><textarea value={mappingText}
          onChange={event => setMappingText(event.target.value)} rows={3} maxLength={12000}
          placeholder="{{title}} = 원본 공고 제목"/>
          <small>HTML에 변수를 직접 적었으면 생략할 수 있어요.</small></label>
      </div>
      <details>
        <summary>양식에서 쓰는 변수</summary>
        <p>공통 정보 <code>{'{{title}}, {{companyName}}, {{period}}, {{method}}, {{steps}}'}</code></p>
        <p>직무 정보 <code>{'{{role}}, {{count}}, {{duties}}, {{requirements}}, {{employment}}, {{salary}}, {{hours}}, {{location}}'}</code></p>
        <p>등록할 HTML에 직무 영역 표시가 있다면 <code>{'{{#jobs}}'}</code>와 <code>{'{{/jobs}}'}</code>를 그대로 두세요.</p>
      </details>
      <button className="ops-secondary" type="submit" disabled={busy}>서식 버전 저장</button>
      {error && <p role="alert" className="recruitment-needed">{error}</p>}
      {saved && <p role="status">{saved.name} v{saved.version} 저장 완료. 채팅에 ‘공고 서식: {saved.code}@{saved.version}’을 입력하면 사용할 수 있어요.</p>}
    </form>
    {!!versions.data?.items.length && <div className="employee-work-table" role="region" aria-label="저장된 공고 서식의 버전" tabIndex={0}>
      <table><thead><tr><th scope="col">서식 이름</th><th scope="col">코드</th><th scope="col">버전</th></tr></thead>
        <tbody>{versions.data.items.map(item => <tr key={item.code+'@'+item.version}>
          <th scope="row">{item.name}</th><td>{item.code}</td><td>v{item.version}</td>
        </tr>)}</tbody>
      </table>
    </div>}
  </details>;
}
