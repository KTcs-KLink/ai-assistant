import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { ArrowUpRight, CheckCircle2, Download, Image, Pencil, RefreshCw, Send } from 'lucide-react';
import { request } from './api';
import { JobNotice } from './RecruitmentNotice';
import { downloadJobKoreaHtml } from './jobKoreaNotice';
import { RECRUITMENT_ROLE_EXAMPLES } from './recruitmentChat';
import { checkedRecruitment, RECRUITMENT, RECRUITMENT_DETAIL_LAYOUT, RECRUITMENT_SECTIONS, recruitmentJobNumber, recruitmentJobs, recruitmentReferences, regenerateRecruitment, THEMES, updateRecruitmentDraft, usesStandardRecruitmentLayout } from './recruitment';
import type { RecruitmentArchiveItem, RecruitmentDraft, RecruitmentReference, RecruitmentSection, RecruitmentTemplate, ThemeChoice } from './recruitment';

const DETAIL_FIELD_ORDER = new Map([
  'role','department','introduction','duties','requirements','career','education','preferred',
  'employment','location','headcount','hours','pay','benefits','steps','start','end','apply','documents',
].map((key,index) => [key,index]));
const IMAGE_TYPES = 'image/jpeg,image/png,image/webp';
const ARCHIVE_LABELS = {draft:'초안',pending_review:'확인 대기',returned:'보완 요청',approved:'승인 완료',published:'게시 완료',withdrawn:'게시 종료'};

export function RecruitmentRolePicker({prompt,disabled,select,openArchive}: {
  prompt: string; disabled: boolean; select: (role: string) => void; openArchive: () => void;
}) {
  return <section className="recruitment-card" aria-label="채용 직무 선택">
    <p>{prompt}</p>
    <ul className="recruitment-list-grid" aria-label="채용 직무 예시">
      {RECRUITMENT_ROLE_EXAMPLES.map(role => <li key={role}>
        <button className="recruitment-list-card" type="button" disabled={disabled} onClick={() => select(role)}>
          <span>{role}</span><ArrowUpRight size={17} aria-hidden="true"/>
        </button>
      </li>)}
    </ul>
    <div className="recruitment-actions">
      <button className="recruitment-button" type="button" disabled={disabled} onClick={openArchive}>작성한 공고 보기</button>
    </div>
  </section>;
}

export function RecruitmentArchive({items,disabled,open}: {
  items: RecruitmentArchiveItem[]; disabled: boolean; open: (item: RecruitmentArchiveItem) => void;
}) {
  return <section className="recruitment-card" aria-label="채용공고 보관함">
    <h3>채용공고 보관함</h3>
    {items.length > 0 ? <ul className="recruitment-list-grid" aria-label="작성한 채용공고">
      {items.map(item => <li key={item.id}>
        <button className="recruitment-list-card" type="button" disabled={disabled} onClick={() => open(item)}>
          <span>{item.title}<small>{ARCHIVE_LABELS[item.status]} · v{item.revision}</small></span>
          <ArrowUpRight size={17} aria-hidden="true"/>
        </button>
      </li>)}
    </ul> : <p>아직 작성한 채용공고가 없어요.</p>}
  </section>;
}

export function RecruitmentTemplateList({items,disabled,start}: {
  items: RecruitmentTemplate[]; disabled: boolean; start: (template?: RecruitmentTemplate) => void;
}) {
  return <section className="recruitment-card" aria-label="채용공고 서식 목록">
    <h3>채용공고 서식 목록</h3>
    <div className="recruitment-actions">
      <button className="recruitment-button" type="button" disabled={disabled} onClick={() => start()}>기본 잡코리아 서식</button>
      {items.map(item => <button className="recruitment-button" key={item.code} type="button" disabled={disabled}
        onClick={() => start(item)}>{item.name} · v{item.version}</button>)}
    </div>
  </section>;
}

export function RecruitmentCard({ messageId, draft, disabled, live, onChange }: {
  messageId: string;
  draft: RecruitmentDraft;
  disabled: boolean;
  live: boolean;
  onChange: (messageId: string, value: RecruitmentDraft) => void;
}) {
  const [editing,setEditing] = useState(false);
  const [values,setValues] = useState(() => ({...draft.role_proposals,...draft.values}));
  const savedTheme = draft.design?.title_palette ? 'auto' : draft.theme;
  const [theme,setTheme] = useState<ThemeChoice>(savedTheme);
  const source = draft.design?.reference;
  const [referenceId,setReferenceId] = useState(source?.id ?? '');
  const [referenceOptions,setReferenceOptions] = useState<RecruitmentReference[]>();
  const [referenceError,setReferenceError] = useState('');
  const [coverFile,setCoverFile] = useState<File>();
  const [benefitsFile,setBenefitsFile] = useState<File>();
  const [removeBenefits,setRemoveBenefits] = useState(false);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const customized = draft.design?.custom_recruitment === true;
  const editable = ['draft','returned'].includes(draft.status) || (customized ? draft.status === 'approved' : draft.status === 'pending_review');
  const pendingReview = draft.status === 'pending_review';
  const standardDesign = usesStandardRecruitmentLayout(draft);
  const jobKoreaTemplate = draft.design?.jobkorea_template === true;
  const makingImage = draft.artwork_state === 'queued' || draft.artwork_state === 'processing';
  const imageFailed = draft.artwork_state === 'failed';
  const awaitingRole = editable && !draft.values.role;
  const guided = draft.role_proposals !== undefined;
  const hasProposals = Object.keys(draft.role_proposals ?? {}).length > 0;
  const canRequest = editable && !editing && draft.can_request_review && !draft.missing.length && !hasProposals && !makingImage && !imageFailed
    && (!customized || !draft.issues.length && draft.status !== 'approved');
  const editorFields = editing && draft.design?.layout === RECRUITMENT_DETAIL_LAYOUT
    ? [...draft.fields].sort((first,second) => (DETAIL_FIELD_ORDER.get(first.key) ?? DETAIL_FIELD_ORDER.size)
      - (DETAIL_FIELD_ORDER.get(second.key) ?? DETAIL_FIELD_ORDER.size))
    : draft.fields;
  const roleChanged = (values.role || '') !== (draft.values.role || '');
  const needsNewDesign = !jobKoreaTemplate && (roleChanged || (theme === 'auto' && !draft.design));
  const previewReference = referenceOptions?.find(reference => reference.id === referenceId) ?? source;
  const sections = previewReference?.form_sections;
  const jobs = customized ? recruitmentJobs(draft.values) : [];
  const editorGroups = customized ? [
    {key:'common',title:'공고 공통 정보',fields:draft.fields.filter(field => recruitmentJobNumber(field.key) === null)},
    ...jobs.map((job,index) => ({key:'job-'+index,title:(jobs.length>1 ? `직무 ${index+1}` : '직무')+(job.role ? ' · '+job.role : ''),
      fields:draft.fields.filter(field => recruitmentJobNumber(field.key) === index+1)})),
  ] : sections ? (Object.keys(RECRUITMENT_SECTIONS) as RecruitmentSection[]).map(section => ({
    key:section, title:RECRUITMENT_SECTIONS[section],
    fields:sections[section].map(key => editorFields.find(field => field.key === key)).filter(field => field !== undefined),
  })) : [{key:'all',title:'',fields:editorFields}];
  const draftWithProposals = {...draft,values:{...draft.role_proposals,...draft.values}};
  const preview = editing && !needsNewDesign
    ? { ...draft, values, title: customized ? values.title || draft.title : draft.title, theme: theme === 'auto' ? 'signature' as const : theme,
        design: draft.design && { ...draft.design, title_palette: theme === 'auto', reference:previewReference },
        benefits_image: removeBenefits ? null : draft.benefits_image }
    : draftWithProposals;
  const unchecked = draft.fields.filter(field => !preview.values[field.key]?.trim() &&
    (field.key !== 'benefits' || !preview.benefits_image));

  useEffect(() => {
    if ((!pendingReview && !makingImage) || !live || editing) return;
    const active = new AbortController();
    let checking = false;
    const check = async () => {
      if (checking || document.visibilityState === 'hidden' || active.signal.aborted) return;
      checking = true;
      try {
        const signal = AbortSignal.any([active.signal,AbortSignal.timeout(12000)]);
        const next = checkedRecruitment(await request<RecruitmentDraft>(RECRUITMENT+'/'+draft.id,'GET',undefined,signal));
        if (!active.signal.aborted && (next.status !== draft.status || next.revision !== draft.revision
          || next.artwork_state !== draft.artwork_state)) onChange(messageId,next);
      } catch {
        // The card also offers an explicit status refresh with error feedback.
      } finally {
        checking = false;
      }
    };
    const timer = window.setInterval(() => void check(),makingImage ? 3000 : 8000);
    window.addEventListener('focus',check);
    return () => { active.abort(); window.clearInterval(timer); window.removeEventListener('focus',check); };
  }, [draft.id,draft.revision,draft.status,draft.artwork_state,editing,live,makingImage,messageId,onChange,pendingReview]);

  async function change(action: 'save' | 'request' | 'withdraw' | 'refresh' | 'image' | 'export') {
    if (busy || disabled) return;
    setBusy(true);
    setError('');
    try {
      const path = RECRUITMENT + '/' + draft.id;
      if (action === 'export') {
        const latest = checkedRecruitment(await request<RecruitmentDraft>(path));
        onChange(messageId,latest);
        if (latest.revision !== draft.revision || latest.approval?.state !== 'approved') {
          throw new Error('공고가 수정됐어요. 최신 승인본에서 다시 저장해 주세요.');
        }
        downloadJobKoreaHtml(latest);
        return;
      }
      const result = action === 'image' ? await regenerateRecruitment(draft)
        : action === 'refresh'
        ? await request<RecruitmentDraft>(path)
        : action === 'withdraw' ? await request<RecruitmentDraft>(path+'/withdraw','POST',{revision:draft.revision})
        : await updateRecruitmentDraft(draft,{
            values,request_review:action==='request',
            ...(theme === savedTheme ? {} : {theme}),
            ...(referenceId && referenceId !== source?.id ? {reference_id:referenceId} : {}),
          }, {cover:coverFile,benefits:benefitsFile,removeBenefits});
      onChange(messageId,checkedRecruitment(result));
      if (action === 'save' || action === 'request') {
        setCoverFile(undefined);
        setBenefitsFile(undefined);
        setRemoveBenefits(false);
        setEditing(false);
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '채용공고를 저장하지 못했어요.');
    } finally {
      setBusy(false);
    }
  }

  async function openEditor() {
    setEditing(true);
    if (jobKoreaTemplate || referenceOptions) return;
    setReferenceError('');
    try {
      setReferenceOptions(await recruitmentReferences());
    } catch (reason) {
      setReferenceError(reason instanceof Error ? reason.message : '참고 공고를 불러오지 못했어요.');
    }
  }

  function closeEditor() {
    setEditing(false);
    setValues(draftWithProposals.values);
    setTheme(savedTheme);
    setReferenceId(source?.id ?? '');
    setCoverFile(undefined);
    setBenefitsFile(undefined);
    setRemoveBenefits(false);
  }

  function editField(key: string, value: string) {
    setValues(previous => {
      const next = {...previous,[key]:value};
      if (key === 'role' && value.trim() !== draft.values.role) {
        for (const [field,proposal] of Object.entries(draft.role_proposals ?? {})) {
          if (next[field] === proposal) delete next[field];
        }
      }
      return next;
    });
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void change('save');
  }

  const title = {
    draft: customized ? '채용공고 맞춤 작성 초안' : '채용공고 초안', pending_review:'채용공고 담당자 확인 대기', returned:'채용공고 보완 요청',
    approved:'채용공고 승인 완료',
    published:'채용공고 게시 완료', withdrawn:'채용공고 게시 종료',
  }[draft.status];
  const description = {
    draft:awaitingRole ? '채용할 직무를 알려 주세요. 예를 들어 ‘직무: AI 엔지니어’라고 입력해 보세요.'
      : hasProposals ? '직무에 맞춰 초안을 채웠어요. 자동 작성 문구와 회사 조건을 확인해 주세요.'
      : draft.missing.length ? '빠진 항목을 채팅에 문장으로 알려 주세요.' : '입력한 내용으로 공고를 작성했어요.',
    pending_review:`담당자에게 v${draft.revision} 확인을 요청했어요. 결재함에서 확인한 버전을 시연 공개채용에 게시할 수 있어요.`,
    returned:'담당자가 보완을 요청했어요. 사유를 확인하고 내용을 수정해 주세요.',
    approved:'담당자가 공고를 승인했어요. 결재함에서 시연 공개채용에 게시할 수 있어요.',
    published:draft.approval?.state === 'approved' ? '담당자가 승인한 버전을 시연 공개채용에 게시했어요.'
      : '시연 공개채용에 게시된 공고예요.',
    withdrawn:'시연 공개채용에서 공고를 내렸어요.',
  }[draft.status];
  return (
    <section className="recruitment-card" aria-label="채용공고 작성 결과">
      <div className="recruitment-result-head">
        <div>
          <h3>{title}</h3>
          <p role="status">{description}</p>
        </div>
        {(draft.status === 'published' || draft.status === 'approved') && <CheckCircle2 size={22} aria-hidden="true" />}
      </div>
      {editable && !awaitingRole && guided && unchecked.length > 0 && <p className="recruitment-needed">
        <strong>확인 필요</strong> {unchecked.map(field => field.label).join(' · ')}
      </p>}
      {editable && !awaitingRole && !guided && draft.missing.length > 0 &&
        <p className="recruitment-needed"><strong>확인할 항목</strong> {draft.missing.join(' · ')}</p>}
      {draft.design?.custom_template ? <p className="recruitment-reference">
        <span>등록 서식</span> {draft.design.custom_template.name} · v{draft.design.custom_template.version}
      </p> : source && <p className="recruitment-reference">
        <span>서식 출처</span>
        <a href={source.source_url} target="_blank" rel="noopener noreferrer">{source.title} <ArrowUpRight size={14} aria-hidden="true" /></a>
      </p>}
      {editable && draft.issues.map(issue => <p className="recruitment-needed" key={issue}>{issue}</p>)}
      {draft.warnings?.map(warning => <p className="recruitment-needed" key={warning}>{warning}</p>)}
      {customized && editable && draft.values.unmapped && <details className="recruitment-needed">
        <summary>배치 확인이 필요한 문구</summary>
        <ul>{draft.values.unmapped.split('\n').map((line,index) => <li key={index}>{line}</li>)}</ul>
      </details>}
      {draft.status === 'draft' && !awaitingRole && draft.auto_review && draft.can_request_review && draft.missing.length > 0
        && <p>필수 항목을 채우면 담당자 확인을 요청해요.</p>}
      {editable && !draft.can_request_review && <p>현재 시연 계정은 초안 작성까지 할 수 있어요.</p>}
      {draft.status==='returned' && draft.approval?.note && <p className="recruitment-needed"><strong>보완 사유</strong> {draft.approval.note}</p>}
      {!!draft.review_history?.length && <details className="recruitment-needed">
        <summary>검토 이력</summary>
        <ul>{draft.review_history.map(entry => <li key={entry.revision}>v{entry.revision} · {
          {pending:'확인 대기',returned:'보완 요청',approved:'승인 완료',cancelled:'요청 취소'}[entry.state]
        }{entry.note && ' · '+entry.note}</li>)}</ul>
      </details>}
      {makingImage && <p className="recruitment-image-status" role="status">
        <Image size={18} aria-hidden="true" /><span>‘{draft.title}’에 맞는 대표 이미지를 만들고 있어요.
          {draft.auto_review && draft.can_request_review && !draft.missing.length && ' 완료되면 담당자에게 확인을 요청해요.'}</span>
      </p>}
      {imageFailed && <p className="recruitment-needed" role="status">대표 이미지를 만들지 못했어요. 아래에서 다시 요청할 수 있어요.</p>}
      {(draft.values.role || editing && values.role) && <JobNotice notice={preview} preview showUnfilled={guided || customized && editable} />}
      {editable && editing && <form className="recruitment-editor" onSubmit={save} aria-label="채용공고 작성 양식">
        {draft.design?.custom_template && <p>등록 서식 미리보기는 변경 내용을 저장하면 반영돼요.</p>}
        {pendingReview && <p>변경 내용을 저장하면 담당자가 수정된 버전을 다시 확인합니다.</p>}
        {draft.status === 'approved' && <p>변경 내용을 저장하면 새 버전으로 작성되고 다시 승인받아야 해요.</p>}
        {needsNewDesign && !coverFile && <p>{standardDesign ? '제목에 맞춰 대표 이미지를 만들 수 있어요.'
          : '저장하면 공고 제목에 맞는 디자인이 표시돼요.'}</p>}
        {!jobKoreaTemplate && <div className="recruitment-editor-options">
          <label>
            <span>공고 서식 선택</span>
            <select value={referenceId} disabled={!referenceOptions || busy || disabled} onChange={event => setReferenceId(event.target.value)}>
              <option value="" disabled>직무에 맞춰 자동 선택</option>
              {referenceOptions?.map(reference => <option value={reference.id} key={reference.id}>{reference.title}</option>)}
            </select>
          </label>
          {referenceError && <div><p role="status">{referenceError}</p>
            <button className="recruitment-button" type="button" onClick={() => void openEditor()}>참고 공고 다시 불러오기</button>
          </div>}
          <label className="recruitment-image-input">
            <span>대표 이미지 첨부</span>
            <input type="file" accept={IMAGE_TYPES} disabled={busy || disabled}
              onChange={event => setCoverFile(event.target.files?.[0])} />
            <small>JPG, PNG, WebP · 5MB 이하</small>
          </label>
        </div>}
        {editorGroups.map(group => <div className="recruitment-field-group" key={group.key}>
          {group.title && <h5>{group.title}</h5>}
          <div className="recruitment-fields">
          {group.fields.map(field => <div key={field.key} className={field.kind === 'multiline' ? 'recruitment-field-wide' : undefined}>
            <label>
              <span>{field.label} {field.required && <small>필수</small>}
                {draft.role_proposals?.[field.key] && values[field.key] === draft.role_proposals[field.key] && <small>자동 작성</small>}
                {guided && !values[field.key]?.trim() && (field.key !== 'benefits' || !preview.benefits_image) && <small>확인 필요</small>}
              </span>
              {field.kind === 'multiline'
                ? <textarea rows={3} maxLength={1600} value={values[field.key] || ''} onChange={event => editField(field.key,event.target.value)} />
                : <input type={field.kind} maxLength={250} min={field.kind === 'number' ? 1 : undefined} value={values[field.key] || ''}
                    onChange={event => editField(field.key,event.target.value)} />}
            </label>
            {field.key === 'benefits' && !jobKoreaTemplate && <div className="recruitment-benefits-upload">
              <label className="recruitment-image-input">
                <span>복리후생 이미지 첨부</span>
                <input type="file" accept={IMAGE_TYPES} disabled={busy || disabled}
                  onChange={event => {
                    setBenefitsFile(event.target.files?.[0]);
                    if (event.target.files?.length) setRemoveBenefits(false);
                  }} />
                <small>JPG, PNG, WebP · 5MB 이하</small>
              </label>
              {draft.benefits_image && !benefitsFile && <button className="recruitment-button" type="button"
                onClick={() => setRemoveBenefits(!removeBenefits)} disabled={busy || disabled}>
                {removeBenefits ? '이미지 유지' : '복리후생 이미지 빼기'}
              </button>}
            </div>}
          </div>)}
          </div>
        </div>)}
        {!standardDesign && <label><span>공고 색상</span>
            <select value={theme} onChange={event => setTheme(event.target.value as ThemeChoice)}>
              <option value="auto">제목에 맞춰 자동 선택</option>
              {Object.entries(THEMES).map(([key,label]) => <option value={key} key={key}>{label}</option>)}
            </select>
        </label>}
        <button className="recruitment-button" type="submit" disabled={busy || disabled}>
          {hasProposals ? '확인한 내용 저장' : draft.auto_review && draft.can_request_review && !makingImage && !imageFailed
            && draft.fields.every(field => !field.required || values[field.key]?.trim()) ? '저장하고 담당자 확인 요청' : '변경 내용 저장'}
        </button>
      </form>}
      {error && <p role="alert" className="recruitment-needed">{error}</p>}
      <div className="recruitment-actions">
        {editable && <button className="recruitment-button" type="button" disabled={busy || disabled}
          onClick={() => editing ? closeEditor() : void openEditor()}>
          <Pencil size={15} aria-hidden="true" />{editing ? '공고 수정 닫기' : guided || jobKoreaTemplate ? '공고 내용 확인·수정' : '공고 수정·이미지 첨부'}
        </button>}
        {editable && standardDesign && !jobKoreaTemplate && draft.values.role && <button className="recruitment-button" type="button"
          disabled={busy || disabled || editing || makingImage} onClick={() => void change('image')}>
          <Image size={15} aria-hidden="true" />대표 이미지 다시 만들기
        </button>}
        {canRequest && !pendingReview && <button className="recruitment-button recruitment-primary" type="button" disabled={busy || disabled} onClick={() => void change('request')}>
          <Send size={15} aria-hidden="true" />담당자 확인 요청
        </button>}
        {(pendingReview || makingImage) && <button className="recruitment-button" type="button" disabled={busy || disabled} onClick={() => void change('refresh')}>
          <RefreshCw size={15} aria-hidden="true" />확인 상태 새로고침
        </button>}
        {customized && draft.approval?.state === 'approved' && <button className="recruitment-button" type="button" disabled={busy || disabled}
          onClick={() => void change('export')}><Download size={15} aria-hidden="true" />승인본 HTML 저장</button>}
        {draft.url && <a className="recruitment-button recruitment-primary" href={draft.url} target="_blank" rel="noreferrer">
          게시된 공고 보기 <ArrowUpRight size={16} aria-hidden="true" />
        </a>}
        {draft.url && <a className="recruitment-button" href="/careers" target="_blank" rel="noreferrer">시연 공개채용 목록</a>}
        {draft.url && draft.can_request_review && <button className="recruitment-button" type="button" disabled={busy || disabled} onClick={() => void change('withdraw')}>게시 내리기</button>}
      </div>
    </section>
  );
}
