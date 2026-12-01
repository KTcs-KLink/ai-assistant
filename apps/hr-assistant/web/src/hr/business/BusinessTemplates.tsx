import { useState } from 'react';
import { ArrowRight, Download, FileText } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useHr } from '../HrContext';
import { PublicFormEvidence, publicFormLabel } from '../publicForm';
import { API, type Catalog, type ChatTemplate, type Template } from './types';

const GROUPS = [
  {id: 'approval', title: '결재 서식'},
  {id: 'employee', title: '직원용 양식'},
  {id: 'report', title: '보고서'},
] as const;
const CATEGORIES = ['전체', '지출·구매', '근태', '인사·복리', '업무보고', '일반'];
type Group = typeof GROUPS[number]['id'];
type Entry = (Template & {kind: 'approval'}) | ChatTemplate;

function ApprovalTemplateCard({ template, onSelect }: {template: Template; onSelect: (template: Template) => void}) {
  const isPublic = template.source.provenance === 'PUBLIC_STATUTORY_FORM' || template.public_form?.kind === 'adapted';
  const base = API + '/templates/' + template.id;
  const official = template.public_form?.original;
  const publishedFile = official?.href || (template.source.files.pdf ? base + '/original/pdf' : null);
  return (
    <article className="bw-template">
      <span className={'bw-source-badge ' + (isPublic ? 'public' : 'mock')}>
        {template.public_form ? publicFormLabel(template.public_form) : (template.source.provenance === 'PUBLIC_STATUTORY_FORM' && !template.source.reference_only ? '공개 법령 서식' : '업무 입력 항목')}
      </span>
      <FileText size={29} />
      <small>{template.category}</small>
      <h4>{template.title}</h4>
      <p>{template.description}</p>
      <div>
        <button type="button" className="bw-secondary" onClick={() => onSelect(template)}>서식으로 기안<ArrowRight size={15} /></button>
        {publishedFile && <a href={publishedFile} download><Download size={14} />공개 서식 원본 받기</a>}
      </div>
      <details>
        <summary>출처·원본 확인</summary>
        {template.public_form && <PublicFormEvidence form={template.public_form} />}
        <p>{template.source.source_version}</p>
        {template.source.reference_only && <p>공개 참고 원본: {template.source.reference_title}<br />{template.source.reference_version}</p>}
        {template.source.source_url && <a href={template.source.source_url} target="_blank" rel="noreferrer">공식 게시처 열기</a>}
        {(['pdf', 'hwp', 'hwpx'] as const).filter(extension => template.source.files[extension]).map(extension => (
          <p key={extension}>
            <a href={base + '/original/' + extension} target={extension === 'pdf' ? '_blank' : undefined}
              rel={extension === 'pdf' ? 'noreferrer' : undefined}>
              {template.source.reference_only ? '공개 참고 원본' : '공개 원본'} {extension.toUpperCase()}
            </a>
          </p>
        ))}
        <p>{template.source.applicability}</p>
        {template.source.files.pdf && <code>PDF SHA256 {template.source.files.pdf.sha256}</code>}
      </details>
    </article>
  );
}

function ChatTemplateCard({ template, canWrite }: {template: ChatTemplate; canWrite: boolean}) {
  const title = <>
    <FileText size={25} aria-hidden="true" />
    <small>{template.category}</small>
    <h4>{template.title}</h4>
  </>;
  return (
    <article className="bw-template bw-chat-template">
      {canWrite ? (
        <Link className="bw-chat-template-link" to={'/hr/assistant?form=' + encodeURIComponent(template.id)}
          aria-label={template.title + ' 채팅에서 작성'}>
          {title}
          <span className="bw-chat-template-action">채팅에서 작성<ArrowRight size={15} /></span>
        </Link>
      ) : <div className="bw-chat-template-content">{title}</div>}
      {template.public_form ? <details><summary>{publicFormLabel(template.public_form)} · 출처</summary>
        <PublicFormEvidence form={template.public_form} /></details> : <small>기관 원본 미확인</small>}
    </article>
  );
}

export default function BusinessTemplates({ catalog, onSelect }: {catalog: Catalog; onSelect: (template: Template) => void}) {
  const { session } = useHr();
  const canWrite = session?.data_scope === 'SELF';
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState<Group | 'all'>('all');
  const [category, setCategory] = useState('전체');
  const entries: Entry[] = [
    ...catalog.templates.map(template => ({
      ...template,
      kind: 'approval' as const,
      category: ['travel', 'attendance'].includes(template.id) ? '근태' : template.category,
    })),
    ...(catalog.chat_templates ?? []),
  ];
  const search = query.trim().toLocaleLowerCase();
  const shown = entries.filter(entry =>
    (selected === 'all' || entry.kind === selected)
    && (selected !== 'approval' || category === '전체' || entry.category === category)
    && [entry.title, entry.category, entry.kind === 'approval' ? entry.description : '']
      .some(value => value.toLocaleLowerCase().includes(search))
  );

  return (
    <>
      <div className="bw-section-head">
        <h2>작성할 서식 선택</h2>
        <span className="bw-count">{shown.length} / {entries.length}개 서식</span>
      </div>
      <div className="bw-list-tools bw-library-tools">
        <div className="bw-filters" role="group" aria-label="서식 종류">
          <button type="button" aria-pressed={selected === 'all'} onClick={() => setSelected('all')}>
            전체 <small>{entries.length}</small>
          </button>
          {GROUPS.map(group => (
            <button key={group.id} type="button" aria-pressed={selected === group.id} onClick={() => setSelected(group.id)}>
              {group.title} <small>{entries.filter(entry => entry.kind === group.id).length}</small>
            </button>
          ))}
        </div>
        <input aria-label="보관함 서식 검색" placeholder="서식 이름·업무로 찾기" value={query}
          onChange={event => setQuery(event.target.value)} maxLength={120} />
      </div>
      {selected === 'approval' && (
        <div className="bw-filters" role="group" aria-label="결재 서식 업무 분류">
          {CATEGORIES.map(name => (
            <button key={name} type="button" aria-pressed={category === name} onClick={() => setCategory(name)}>
              {name} <small>{entries.filter(entry => entry.kind === 'approval' && (name === '전체' || entry.category === name)).length}</small>
            </button>
          ))}
        </div>
      )}
      {!canWrite && shown.some(entry => entry.kind !== 'approval') && (
        <p className="bw-footnote">직원용 양식과 보고서는 개인 계정으로 로그인해 작성할 수 있어요.</p>
      )}
      {GROUPS.map(group => {
        const matches = shown.filter(entry => entry.kind === group.id);
        if (!matches.length) return null;
        return (
          <section className="bw-template-section" key={group.id}>
            <h3>{group.title}</h3>
            <div className="bw-template-grid">
              {matches.map(entry => entry.kind === 'approval'
                ? <ApprovalTemplateCard key={entry.id} template={entry} onSelect={onSelect} />
                : <ChatTemplateCard key={entry.id} template={entry} canWrite={canWrite} />)}
            </div>
          </section>
        );
      })}
      {!shown.length && (
        <div className="bw-empty">
          <FileText size={28} />
          <h3>검색 조건에 맞는 서식이 없습니다</h3>
          <button type="button" className="bw-secondary" onClick={() => { setQuery(''); setSelected('all'); setCategory('전체'); }}>
            전체 서식 보기
          </button>
        </div>
      )}
    </>
  );
}
