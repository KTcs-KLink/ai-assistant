import { useState } from 'react';
import { Copy, Download, ExternalLink, RefreshCw } from 'lucide-react';
import { WorkspaceDialog } from '../HrWorkspaceShell';
import { control, useControl } from '../operations';
import { JobNotice } from '../RecruitmentNotice';
import { downloadJobKoreaHtml, jobKoreaPostingHtml } from '../jobKoreaNotice';
import { checkedRecruitment, RECRUITMENT_APPROVALS, RECRUITMENT_DETAIL_LAYOUT, recruitmentJobs, type RecruitmentReviewItem } from '../recruitment';
import { QueryError } from './ui';
import { RecruitmentTemplates } from './RecruitmentTemplates';

const STATE = {draft:'초안',pending_review:'담당자 확인 대기',returned:'보완 요청',approved:'승인 완료 · 게시 전',
  published:'시연 공개채용 게시 완료',withdrawn:'게시 종료'};

function approvedNoticeText(item: RecruitmentReviewItem) {
  const fields = item.values;
  const reference = item.design?.reference;
  const labels = new Map(item.fields.map(field => [field.key,field.label]));
  const lines = (...keys: string[]) => keys.flatMap(key => fields[key]
    ? [(labels.get(key) || key) + ' ' + fields[key] + (key === 'headcount' ? '명' : '')]
    : []);
  const section = (title: string, entries: string[]) => entries.length ? [title,...entries].join('\n') : '';
  if (item.design?.custom_recruitment) {
    const dates = fields.end && !fields.start ? fields.end+'까지' : [fields.start,fields.end].filter(Boolean).join(' ~ ');
    return [item.title,fields.company,fields.introduction,...recruitmentJobs(fields).map((job,index) =>
      section(job.role || `직무 ${index+1}`,['department','headcount','duties','requirements','career','education','preferred',
        'employment','workdays','hours','pay','location','transport'].flatMap(key => job[key]
        ? [`${labels.get(key) || key} ${job[key]}${key==='headcount' ? '명' : ''}`] : []))),
    section('접수 및 지원',[...(dates ? ['접수 기간 '+dates] : []),...lines('apply','documents')]),
    section('채용 절차 및 일정',lines('steps','screening_result','screening_notice','interview','interview_notice','onboarding')),
    section('복리후생',lines('benefits')),section('기타',lines('contact','notes'))].filter(Boolean).join('\n\n');
  }
  const dates = [fields.start,fields.end].filter(Boolean).join(' ~ ');
  const conditions = section('근무 조건',lines('employment','headcount','workdays','hours','pay','location','transport'));
  const duties = section(reference?.duties_label ?? '주요 업무',fields.duties ? [fields.duties] : []);
  const qualifications = section(reference?.qualifications_label ?? '지원 자격',[
    ...lines('career','education'),
    ...(fields.requirements ? [fields.requirements] : []),
    ...lines('preferred'),
  ]);
  const benefits = section('복리후생',fields.benefits ? [fields.benefits] : []);
  const steps = section('전형 절차',[
    ...(fields.steps ? [fields.steps] : []),
    ...lines('screening_result','screening_notice','interview','interview_notice','onboarding'),
  ]);
  const application = section('접수 및 지원',[
    ...(dates ? ['접수 기간 '+dates] : []),
    ...lines('apply','documents'),
  ]);
  const body = item.design?.layout === RECRUITMENT_DETAIL_LAYOUT ? [
    section('모집 업무·지원 자격',(reference?.qualifications_first ? [qualifications,duties] : [duties,qualifications]).filter(Boolean)),
    conditions,
    benefits,
    section('전형·접수',(reference?.application_first ? [application,steps] : [steps,application]).filter(Boolean)),
  ] : [conditions,duties,qualifications,benefits,steps,application];
  return [
    item.title,
    lines('department','role').join('\n'),
    fields.introduction,
    ...body,
    section('기타사항',fields.notes ? [fields.notes] : []),
  ].filter(Boolean).join('\n\n');
}

function ApprovedNoticeExport({item}: {item: RecruitmentReviewItem}) {
  const [copyState,setCopyState] = useState<'ready'|'copied'|'manual'>('ready');
  const [statusError,setStatusError] = useState('');
  const formatted = item.design?.jobkorea_template === true;
  const text = approvedNoticeText(item);

  async function currentApproved() {
    if (!item.design?.custom_recruitment) return item;
    setStatusError('');
    try {
      const latest = checkedRecruitment(await control<RecruitmentReviewItem>(RECRUITMENT_APPROVALS+'/'+item.id));
      if (latest.revision === item.revision && latest.approval?.state === 'approved') return latest;
    } catch {
      // A revision with no active review is deliberately invisible to the reviewer.
    }
    setStatusError('현재 승인된 버전을 확인하지 못했어요. 목록을 새로고침해 주세요.');
    return null;
  }

  async function copyNotice() {
    const approved = await currentApproved();
    if (!approved) return;
    try {
      if (formatted) {
        await navigator.clipboard.write([new ClipboardItem({
          'text/html':new Blob([jobKoreaPostingHtml(approved)],{type:'text/html'}),
          'text/plain':new Blob([text],{type:'text/plain'}),
        })]);
      } else {
        await navigator.clipboard.writeText(text);
      }
      setCopyState('copied');
    } catch {
      setCopyState('manual');
    }
  }

  async function downloadHtml() {
    const approved = await currentApproved();
    if (approved) downloadJobKoreaHtml(approved);
  }

  return <section className="recruitment-registration" aria-label="승인본 내보내기">
    <h3>승인본 내보내기</h3>
    <div className="recruitment-actions">
      <button className="ops-secondary" type="button" onClick={() => void copyNotice()}>
        <Copy size={15} aria-hidden="true" />{formatted ? '글꼴·표 포함 복사' : '공고 본문 복사'}
      </button>
      {formatted && <button className="ops-secondary" type="button" onClick={() => void downloadHtml()}>
        <Download size={15} aria-hidden="true" />공고 HTML 저장
      </button>}
      {item.image && <a className="ops-secondary" href={item.image.url+'?download=true'} download>
        <Download size={15} aria-hidden="true" />승인 이미지 다운로드
      </a>}
      {item.benefits_image && <a className="ops-secondary" href={item.benefits_image.url+'?download=true'} download>
        <Download size={15} aria-hidden="true" />복리후생 이미지 다운로드
      </a>}
    </div>
    {statusError && <p role="alert">{statusError}</p>}
    {copyState === 'copied' && <p role="status">{formatted ? '표와 글꼴을 포함해 공고를 복사했어요.' : '승인된 공고 본문을 복사했어요.'}</p>}
    {copyState === 'manual' && formatted && <p role="status">자동 복사를 사용할 수 없어요. 공고 HTML을 저장해 주세요.</p>}
    {copyState === 'manual' && !formatted && <label>승인된 본문을 선택해 복사하세요.
      <textarea rows={6} value={text} readOnly onFocus={event => event.currentTarget.select()} />
    </label>}
  </section>;
}

export function RecruitmentApprovals() {
  const queue = useControl<{ items: RecruitmentReviewItem[] }>(RECRUITMENT_APPROVALS);
  const [item,setItem] = useState<RecruitmentReviewItem | null>(null);
  const [note,setNote] = useState('');
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');

  async function open(id: string) {
    setBusy(true);
    setError('');
    try {
      const value = await control<RecruitmentReviewItem>(RECRUITMENT_APPROVALS+'/'+id);
      checkedRecruitment(value);
      setItem(value);
      setNote('');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '공고 확인 요청을 열지 못했어요.');
    } finally {
      setBusy(false);
    }
  }

  async function decide(decision: 'approved' | 'returned', publishToSite = true) {
    if (!item || busy) return;
    setBusy(true);
    setError('');
    try {
      const result = await control<RecruitmentReviewItem>(RECRUITMENT_APPROVALS+'/'+item.id,'POST',{
        revision:item.revision, decision, confirmed:true, note:note.trim(), publish_to_site:publishToSite,
      });
      checkedRecruitment(result);
      setItem(result);
      queue.refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '공고의 확인 결과를 저장하지 못했어요.');
      queue.refresh();
    } finally {
      setBusy(false);
    }
  }

  return <section className="ops-panel recruitment-approval-panel" aria-label="채용공고 확인 요청">
    <header className="recruitment-result-head">
      <div><h2>채용공고 확인 요청</h2><p>승인한 버전을 K:LINK 시연 공개채용에 게시할 수 있어요.</p></div>
      <div className="recruitment-actions">
        <a className="ops-secondary" href="/careers" target="_blank" rel="noreferrer">시연 공개채용 보기 <ExternalLink size={15} aria-hidden="true" /></a>
        <button className="ops-secondary" type="button" onClick={queue.refresh}><RefreshCw size={14} aria-hidden="true" />공고 목록 새로고침</button>
      </div>
    </header>
    <QueryError error={queue.error} retry={queue.refresh} />
    <RecruitmentTemplates />
    {!item && error && <p role="alert" className="recruitment-needed">{error}</p>}
    <div className="employee-work-table" role="region" aria-label="채용공고 확인 목록" tabIndex={0}>
      <table>
        <thead><tr><th scope="col">공고</th><th scope="col">요청 계정</th><th scope="col">버전</th><th scope="col">상태</th><th scope="col">확인</th></tr></thead>
        <tbody>{queue.data?.items.length ? queue.data.items.map(row => <tr key={row.id}>
          <th scope="row">{row.title}</th><td>{row.applicant}</td><td>v{row.revision}</td><td>{STATE[row.status]}</td>
          <td><button className="ops-secondary" type="button" disabled={busy} onClick={() => void open(row.id)}>공고 미리보기</button></td>
        </tr>) : <tr><td colSpan={5}>{queue.loading ? '불러오는 중…' : '확인 요청이 없어요.'}</td></tr>}</tbody>
      </table>
    </div>
    {item && <WorkspaceDialog title={item.title+' · v'+item.revision} close={() => { if (!busy) { setItem(null); setError(''); } }}>
      <section className="recruitment-approval-detail" aria-label="채용공고 담당자 확인">
        <p role="status"><strong>{STATE[item.status]}</strong> · 요청 계정 {item.applicant}</p>
        {item.warnings?.map(warning => <p className="recruitment-needed" key={warning}>{warning}</p>)}
        {item.design?.custom_recruitment && item.values.unmapped && <details className="recruitment-needed">
          <summary>배치 확인이 필요한 문구</summary>
          <ul>{item.values.unmapped.split('\n').map((line,index) => <li key={index}>{line}</li>)}</ul>
        </details>}
        <JobNotice notice={item} preview />
        {item.status === 'pending_review' && <>
          <label>검토 의견{(item.warnings?.length || item.values.unmapped) ? ' · 검수 의견 필수' : ''}
            <textarea value={note} onChange={event => setNote(event.target.value)} rows={3} maxLength={800}
              placeholder="보완 요청 시 수정할 내용을 적어 주세요." disabled={busy} />
          </label>
          <div className="recruitment-actions">
            <button className="ops-secondary" type="button" disabled={busy || !note.trim()} onClick={() => void decide('returned')}>보완 요청</button>
            <button className="ops-secondary" type="button" disabled={busy || !!(item.warnings?.length || item.values.unmapped) && !note.trim()} onClick={() => void decide('approved',false)}>승인만 저장</button>
            <button className="ops-primary" type="button" disabled={busy || !!(item.warnings?.length || item.values.unmapped) && !note.trim()} onClick={() => void decide('approved')}>승인하고 시연 공개채용에 게시</button>
          </div>
        </>}
        {item.approval?.decided_at && <p>처리 담당자 {item.approval.reviewer}{item.approval.note && ' · '+item.approval.note}</p>}
        {item.url && <a className="ops-primary" href={item.url} target="_blank" rel="noreferrer">게시된 공고 보기 <ExternalLink size={15} aria-hidden="true" /></a>}
        {item.status === 'approved' && <button className="ops-primary" type="button" disabled={busy} onClick={() => void decide('approved')}>시연 공개채용에 게시</button>}
        {(item.status === 'approved' || item.status === 'published') && item.approval?.state === 'approved' &&
          <ApprovedNoticeExport key={item.id+':'+item.revision} item={item} />}
        {error && <p role="alert" className="recruitment-needed">{error}</p>}
        {error && <button className="ops-secondary" type="button" disabled={busy} onClick={() => void open(item.id)}>최신 버전 다시 열기</button>}
      </section>
    </WorkspaceDialog>}
  </section>;
}
