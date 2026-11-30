import { downloadFilledForm } from '../downloadFilledForm';
import { PublicFormEvidence, publicFormLabel } from '../publicForm';
import { useImperativeHandle, useRef, useState, type FormEvent, type Ref } from 'react';
import { ArrowLeft, Check, CheckCheck, ChevronDown, Download, Eye, FileText, Paperclip, Save, Send, ShieldCheck, Undo2, X } from 'lucide-react';
import { control } from '../operations';
import { WorkspaceDialog } from '../HrWorkspaceShell';
import { startsWithFormField, type FormDraftEditor } from '../formDraft';
import BusinessLineItems from './BusinessLineItems';
import BusinessPdfPreview from './BusinessPdfPreview';
import { API, STATES, dateTime, today, type Actor, type Document, type Draft, type FormField, type Template } from './types';

interface Props {
  template:Template;doc?:Document;draft:Draft|null;actors:Actor[];actor:Actor;busy:boolean;
  close:()=>void;onSaved:(doc:Document)=>void;
  formDraftRef?: Ref<FormDraftEditor>;
  execute:<T>(task:()=>Promise<T>,message?:string)=>Promise<T|undefined>;
}
const EVENT_NAMES:Record<string,string>={draft_created:'초안 생성',draft_saved:'임시저장',submit:'결재 상신',publish:'보고 제출',approve:'승인',return:'반려',withdraw:'기안 회수',attachment_added:'파일 첨부'};
const BLANK_REASON = new Set(['연가','지각','조퇴','외출','특별휴가(육아시간)']);

function initialValues(template:Template,actor:Actor,draft:Draft|null):Record<string,string>{
  if(draft?.chatFields){
    return Object.fromEntries(template.fields.map(({key})=>[key,draft.chatFields?.[key] ??
      (key==='department'?actor.department:key==='person'?actor.name:'')]));
  }
  return Object.fromEntries(template.fields.map(f=>[f.key,f.key==='department'?actor.department:f.key==='person'?actor.name:f.key==='grade'?'사원':f.type==='date'?(f.key==='start'&&draft?.occurrence?draft.occurrence:today()):f.type==='datetime-local'?(f.key==='end'&&['leave','overtime'].includes(template.id)?'':today()+'T09:00'):f.type==='select'?f.options[0]:'' ]));
}
export default function BusinessEditor({template,doc,draft,actors,actor,busy,close,onSaved,execute,formDraftRef}:Props){
  const [title,setTitle]=useState(doc?.title??template.title),[fields,setFields]=useState<Record<string,string>>(()=>doc?.fields??initialValues(template,actor,draft));
  const [reviewers,setReviewers]=useState(doc?.reviewers??['lead','hr'].filter(id=>id!==actor.id)),[references,setReferences]=useState(doc?.references??[]),[visibility,setVisibility]=useState(doc?.visibility??'participants');
  const [preview,setPreview]=useState(false),[action,setAction]=useState(''),[note,setNote]=useState('');
  const form=useRef<HTMLFormElement>(null),fileInput=useRef<HTMLInputElement>(null);
  const canEdit=!doc||doc.can_edit,kind=doc?.kind??draft?.kind??'approval';
  const groups=[...new Set(template.fields.map(f=>f.section))];
  const actorName=(id:string)=>actors.find(a=>a.id===id)?.name??id;
  const currentSource=doc?.source??template.source;
  const publicForm=doc?.public_form ?? template.public_form;
  const hasPublicPdf = template.public_form_pdf;
  useImperativeHandle(formDraftRef,()=>({
    target:'approval:'+template.id,
    acceptsField: text => canEdit && !busy && startsWithFormField(text,template.fields),
    apply(incoming){
      if(!canEdit || busy || kind!=='approval' || !Object.keys(incoming).length
        || Object.keys(incoming).some(key=>!template.fields.some(field=>field.key===key))) return false;
      setFields(previous=>({...previous,...incoming}));
      return true;
    },
    requestApproval: kind === 'approval' ? async () => {
      if (!canEdit || busy) return '상신할 수 있는 기안 문서를 열어 주세요.';
      if (!form.current?.reportValidity()) return '상신하기 전에 표시된 필수 항목을 채워 주세요.';
      if (!reviewers.length) return '결재자를 한 명 이상 지정해 주세요.';
      return await prepareSubmission()
        ? '결재선과 내용을 확인한 뒤 ‘제출 확정’을 눌러 주세요.'
        : '문서를 저장하지 못했어요. 표시된 내용을 확인해 주세요.';
    } : undefined,
  }));
  const missing=draft?.chatFields ? template.fields.filter(field=>field.required&&!fields[field.key]?.trim()) : [];
  async function save(openPreview=false){
    const body={title,fields,reviewers:kind==='approval'?reviewers:[],references:kind==='approval'?references:[],visibility};
    const saved=await execute(()=>doc?control<Document>(`${API}/documents/${doc.id}`,'PUT',{...body,revision:doc.revision})
      :control<Document>(API+'/documents','POST',{...body,template_id:template.id,kind,folder_id:draft?.folder_id,occurrence:draft?.occurrence}),'문서를 임시저장했습니다.');
    if(saved){onSaved(saved);if(openPreview && hasPublicPdf)setPreview(true);}return saved;
  }
  const hasPublicHwp = publicForm?.asset_status === 'fillable_hwp';
  async function downloadDraft() {
    const saved = canEdit ? await save() : doc;
    if (!saved) return;
    const suffix = hasPublicHwp ? '/hwp' : '/pdf?download=true';
    await execute(() => downloadFilledForm(API + '/documents/' + saved.id + suffix,
      template.id + (hasPublicHwp ? '-filled.hwp' : '-filled.pdf')));
  }
  async function prepareSubmission() {
    const saved = await save();
    if (!saved) return false;
    setAction(kind === 'approval' ? 'submit' : 'publish');
    return true;
  }
  async function submit(event:FormEvent){event.preventDefault();await prepareSubmission();}
  async function confirm(){
    if(!doc)return;
    const changed=await execute(()=>control<Document>(`${API}/documents/${doc.id}/actions`,'POST',{action,revision:doc.revision,note,confirmed:true}),action==='approve'?'현재 차례의 승인을 기록했습니다.':action==='return'?'반려 의견을 기록했습니다.':action==='withdraw'?'문서를 회수했습니다.':'문서를 제출했습니다.');
    if(changed){onSaved(changed);setAction('');setNote('');}
  }
  async function attach(file:File){
    if(!doc)return;
    const body=new FormData();body.append('revision',String(doc.revision));body.append('file',file);
    const saved=await execute(async()=>{
      const response=await fetch(`${API}/documents/${doc.id}/attachments`,{method:'POST',credentials:'same-origin',body});
      const data=await response.json();if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:'파일을 첨부하지 못했습니다.');return data as Document;
    },'첨부파일을 저장했습니다.');
    if(saved)onSaved(saved);
  }
  function update(field:FormField,value:string){setFields(old=>({...old,[field.key]:value,...(template.id==='attendance'&&field.key==='kind'&&BLANK_REASON.has(value)?{reason:''}:{})}));}
  return <div className="bw-editor">
    <div className="bw-editor-bar"><button className="bw-quiet" disabled={busy} onClick={close}><ArrowLeft size={17}/>문서 목록</button><span className={'bw-status '+(doc?.status??'draft')}>{STATES[doc?.status??'draft']}</span><span>{doc?`${doc.id.slice(0,8).toUpperCase()} · 버전 ${doc.revision}`:'새 문서'}</span><div/>{(hasPublicPdf || hasPublicHwp) && canEdit && <button type="button" className="bw-secondary" disabled={busy} onClick={() => void downloadDraft()}><Download size={16}/>작성한 원본 받기</button>}{doc && !canEdit && hasPublicHwp && <a className="bw-secondary" href={API+'/documents/'+doc.id+'/hwp'} download><Download size={16}/>저장한 내용으로 HWP 받기</a>}{doc&&!canEdit&&hasPublicPdf&&<><button className="bw-secondary" onClick={()=>setPreview(true)}><Eye size={16}/>서식 미리보기</button><a className="bw-secondary" href={`${API}/documents/${doc.id}/pdf?download=true`}><Download size={16}/>PDF 받기</a></>}</div>
    <div className="bw-editor-grid"><form ref={form} className="bw-document" onSubmit={e=>void submit(e)}>
      <header><span className={'bw-source-badge '+(currentSource.provenance==='PUBLIC_STATUTORY_FORM'||publicForm?.kind==='adapted'?'public':'mock')}>{currentSource.provenance==='PUBLIC_STATUTORY_FORM'?'공개 원본 서식 적용':publicForm ? publicFormLabel(publicForm) : '원본 확인 필요'}</span><h2>{template.title}</h2><p>{publicForm?.kind==='adapted' ? publicForm.title : template.title===template.description ? '' : template.description}</p>{draft?.occurrence&&<p>보고 회차 {draft.occurrence}</p>}
        {missing.length>0&&<p className="bw-hint">{missing[0].label} 항목을 채워 주세요. 다음 메시지에 ‘{missing[0].label}: 내용’처럼 알려 주면 같은 양식에 추가돼요.</p>}</header>
      <label className="bw-title-field">문서 제목<input aria-label="문서 제목" required maxLength={120} value={title} readOnly={!canEdit} disabled={busy} onChange={e=>setTitle(e.target.value)}/></label>
      {groups.map(group=><fieldset key={group} className="bw-field-section"><legend>{group}</legend><div className="bw-fields-grid">{template.fields.filter(f=>f.section===group).map(field=>{
        const blank=template.id==='attendance'&&field.key==='reason'&&BLANK_REASON.has(fields.kind);
        const id='bw-'+field.key;
        if(field.type==='line_items')return <div key={field.key} className="bw-wide"><h3 className="bw-items-title">{field.label}{field.required&&<b aria-hidden="true"> *</b>}</h3><BusinessLineItems field={field} value={fields[field.key]||''} onChange={value=>update(field,value)} disabled={busy} readOnly={!canEdit}/></div>;
        return <label key={field.key} htmlFor={id} className={field.type==='textarea'?'bw-wide':''}><span>{field.label}{field.required&&<b aria-hidden="true"> *</b>}</span>{!canEdit?<div className="bw-read-value">{fields[field.key]||'기재 없음'}</div>:field.type==='textarea'?<textarea id={id} required={field.required} maxLength={field.max_length} rows={field.key==='performance'||field.key==='plan'?5:3} disabled={busy||blank} value={fields[field.key]||''} onChange={e=>update(field,e.target.value)}/>:field.type==='select'?<select id={id} required={field.required} disabled={busy} value={fields[field.key]||''} onChange={e=>update(field,e.target.value)}><option value="">선택해 주세요</option>{field.options.map(option=><option key={option}>{option}</option>)}</select>:<input id={id} type={field.type} required={field.required} maxLength={field.max_length} min={field.type==='number'?0:undefined} max={field.type==='number'?999999999999:undefined} disabled={busy} value={fields[field.key]||''} placeholder={field.key==='duration'?'예: 1일 / 2시간':undefined} onChange={e=>update(field,e.target.value)} onInput={['date','datetime-local','time'].includes(field.type)?e=>update(field,e.currentTarget.value):undefined}/>}<small>{blank?'원본 비고 3에 따라 이 종별의 사유란은 비워 둡니다.':field.type==='textarea'&&canEdit?`${(fields[field.key]||'').length} / ${field.max_length}자`:''}</small></label>;
      })}</div></fieldset>)}
      <fieldset className="bw-field-section"><legend>첨부파일</legend><p className="bw-hint">PDF·TXT · 파일당 5MB 이하 · 최대 5개. 임시저장 후 첨부할 수 있습니다.</p>{doc?.attachments.map(a=><a className="bw-attachment" key={a.id} href={`${API}/documents/${doc.id}/attachments/${a.id}`}><Paperclip size={15}/>{a.name}<small>{Math.ceil(a.bytes/1024)} KB</small><Download size={14}/></a>)}{canEdit&&<><input ref={fileInput} type="file" accept=".pdf,.txt" aria-label="문서 첨부파일" hidden onChange={e=>{const file=e.target.files?.[0];if(file)void attach(file);e.target.value='';}}/><button className="bw-secondary" type="button" disabled={!doc||busy||(doc.attachments.length>=5)} onClick={()=>fileInput.current?.click()}><Paperclip size={15}/>파일 첨부</button></>}</fieldset>
      {canEdit&&<footer className="bw-editor-actions"><button type="button" className="bw-secondary" disabled={busy} onClick={()=>void save()}><Save size={16}/>임시저장</button>{hasPublicPdf && <button type="button" className="bw-secondary" disabled={busy} onClick={()=>void save(true)}><Eye size={16}/>저장하고 미리보기</button>}<button className="bw-primary" disabled={busy}><Send size={16}/>{kind==='approval'?(doc?.status==='returned'?'보완 후 재상신':'결재 상신'):'보고 제출'}</button></footer>}
    </form>
    <aside className="bw-editor-aside">
      {kind==='approval'?<section className="bw-side-card"><header><h3>결재선</h3><span>순차 결재</span></header><p className="bw-hint">기안자 → 1차 검토 → 최종 승인</p><ol className="bw-approval-line"><li className="done"><span><Check size={14}/></span><div><strong>{actorName(doc?.owner??actor.id)}</strong><small>기안자</small></div></li>{reviewers.map((id,index)=>{
        const approved=doc?.approvals.find(a=>a.step===index);
        return <li key={index} className={approved?'done':doc?.status==='pending'&&doc.step===index?'current':''}><span>{index+1}</span><div>{canEdit?<label>{index+1}차 결재자<select aria-label={`${index+1}차 결재자`} value={id} disabled={busy} onChange={e=>setReviewers(old=>old.map((v,i)=>i===index?e.target.value:v))}>{actors.filter(a=>a.role==='approver'&&a.id!==actor.id).map(a=><option key={a.id} value={a.id}>{a.name} · {a.title}</option>)}</select></label>:<><strong>{actorName(id)}</strong><small>{approved?approved.action==='approve'?'승인':'반려':doc?.status==='pending'&&doc.step===index?'현재 결재 차례':'결재 예정'}</small></>}{approved?.note&&<p>{approved.note}</p>}</div>{canEdit&&<button type="button" aria-label={`${index+1}차 결재자 삭제`} disabled={busy} onClick={()=>setReviewers(old=>old.filter((_,i)=>i!==index))}><X size={15}/></button>}</li>;
      })}</ol>{canEdit&&reviewers.length<2&&<button type="button" className="bw-quiet" disabled={busy} onClick={()=>{const next=actors.find(a=>a.role==='approver'&&a.id!==actor.id&&!reviewers.includes(a.id));if(next)setReviewers(old=>[...old,next.id]);}}>+ 결재자 추가</button>}
      <hr/><h3>참조·열람</h3>{canEdit?<><div className="bw-people vertical">{actors.filter(a=>a.id!==actor.id).map(a=><label key={a.id}><input type="checkbox" disabled={busy} checked={references.includes(a.id)} onChange={e=>setReferences(old=>e.target.checked?[...old,a.id]:old.filter(id=>id!==a.id))}/>{a.name} · {a.title}</label>)}</div><label>열람 범위<select aria-label="결재 문서 열람 범위" value={visibility} disabled={busy} onChange={e=>setVisibility(e.target.value)}><option value="participants">기안자·결재자·참조자</option><option value="department">소속 부서 공개</option></select></label><p className="bw-hint">임시저장 문서는 기안자만 열람합니다.</p></>:<p>{references.length?references.map(actorName).join(', '):'지정된 참조자 없음'}<br/>{visibility==='department'?'소속 부서 공개':'기안자·결재자·참조자 열람'}</p>}</section>:<section className="bw-side-card"><ClipboardReport/><h3>회차별 업무보고</h3><p>보고 제출 후 운영자와 지정된 열람자가 확인할 수 있습니다. 전자결재의 승인 흐름과 별개로 기록합니다.</p></section>}
      {doc&&(doc.can_approve||doc.can_withdraw)&&<section className="bw-side-card bw-review-actions"><h3>{doc.can_approve?'내 결재 차례입니다':'기안 관리'}</h3>{doc.can_approve&&<><p>본문·첨부·공개 원본을 확인한 뒤 처리하세요.</p><button className="bw-primary" disabled={busy} onClick={()=>setAction('approve')}><CheckCheck size={17}/>승인</button><button className="bw-secondary" disabled={busy} onClick={()=>setAction('return')}>반려·보완 요청</button></>}{doc.can_withdraw&&<button className="bw-secondary" disabled={busy} onClick={()=>setAction('withdraw')}><Undo2 size={15}/>기안 회수</button>}</section>}
      <section className="bw-side-card bw-source-card"><header><h3>서식 출처</h3><ShieldCheck size={16}/></header>{publicForm && <PublicFormEvidence form={publicForm}/>}{!publicForm && <><strong>{currentSource.publisher}</strong><p>{currentSource.source_version}</p><p>{currentSource.applicability}</p></>}{currentSource.source_url&&<a href={currentSource.source_url} target="_blank" rel="noreferrer">공식 게시처<ArrowLeft size={13}/></a>}{currentSource.files.pdf&&<a href={`${API}/templates/${template.id}/original/pdf`} target="_blank" rel="noreferrer">{currentSource.reference_only?'공개 참고 원본 PDF':'공개 원본 PDF'}<Download size={13}/></a>}{currentSource.files.hwp&&<a href={`${API}/templates/${template.id}/original/hwp`}>공개 원본 HWP<Download size={13}/></a>}{currentSource.files.hwpx&&<a href={`${API}/templates/${template.id}/original/hwpx`}>공개 참고 원본 HWPX<Download size={13}/></a>}{!publicForm && currentSource.reference_only&&<p>{currentSource.reference_title}<br/>{currentSource.reference_version}</p>}{!hasPublicPdf && !hasPublicHwp && <small>원본 파일에서 직접 작성할 수 있습니다.</small>}</section>
      {!!doc?.events.length&&<section className="bw-side-card"><h3>처리 이력</h3><ol className="bw-history">{doc.events.slice().reverse().map((event,index)=><li key={`${event.at}-${index}`}><strong>{EVENT_NAMES[event.action]??event.action}</strong><span>{actorName(event.actor)} · {dateTime(event.at)}</span>{event.note&&<p>{event.note}</p>}</li>)}</ol>{doc.submitted_versions.length>0&&<details><summary>제출 당시 내용 확인<ChevronDown size={14}/></summary>{doc.submitted_versions.map(version=><details key={version.revision}><summary>버전 {version.revision} · {dateTime(version.at)}</summary><strong>{version.title}</strong>{template.fields.filter(f=>version.fields[f.key]).map(f=>f.type==='line_items'?<div key={f.key}><strong>{f.label}</strong><BusinessLineItems field={f} value={version.fields[f.key]} onChange={()=>{}} disabled readOnly/></div>:<p key={f.key}>{f.label}: {version.fields[f.key]}</p>)}</details>)}</details>}</section>}
    </aside></div>
    {preview&&doc&&hasPublicPdf&&<WorkspaceDialog title="작성 서식 미리보기" close={()=>setPreview(false)} className="bw-pdf-dialog"><div className="bw-pdf-tools"><p>작성 서식과 입력·결재 기록을 확인합니다.</p><a className="bw-primary" href={`${API}/documents/${doc.id}/pdf?download=true`}><Download size={16}/>PDF 받기</a></div><BusinessPdfPreview key={`${doc.id}-${doc.revision}`} id={doc.id} revision={doc.revision}/><p className="bw-hint">PDF를 표시하지 못하면 <a href={`${API}/documents/${doc.id}/pdf`} target="_blank" rel="noreferrer">새 창에서 열기</a>를 이용하세요.</p></WorkspaceDialog>}
    {action&&doc&&<WorkspaceDialog title={action==='return'?'반려·보완 요청':action==='approve'?'결재 승인':action==='withdraw'?'기안 회수':kind==='approval'?'결재 상신 확인':'보고 제출 확인'} close={()=>setAction('')} className="bw-dialog"><form className="bw-confirm" onSubmit={e=>{e.preventDefault();void confirm();}}><FileText size={27}/><h3>{doc.title}</h3><p>{action==='approve'?`${actor.name}의 현재 차례 승인을 기록합니다.`:action==='return'?'반려 사유와 함께 작성자에게 보완을 요청합니다.':action==='withdraw'?'아직 결재자가 처리하지 않은 기안을 회수합니다.':kind==='approval'?`결재선 ${doc.reviewers.map(actorName).join(' → ')}에 상신합니다.`:'이 회차의 보고를 제출합니다. 제출 후 본문은 수정할 수 없습니다.'}</p><label>{action==='return'?'반려 사유(필수)':'처리 의견(선택)'}<textarea aria-label="처리 의견" required={action==='return'} maxLength={500} rows={3} value={note} onChange={e=>setNote(e.target.value)}/></label><p className="bw-hint">가상 직원의 로컬 시연이며 실제 회사의 결재 효력은 없습니다.</p><footer><button type="button" className="bw-quiet" onClick={()=>setAction('')}>취소</button><button className="bw-primary" disabled={busy}>{action==='approve'?'승인 확정':action==='return'?'반려 확정':action==='withdraw'?'회수 확정':'제출 확정'}</button></footer></form></WorkspaceDialog>}
  </div>;
}
function ClipboardReport(){return <FileText size={25}/>;}
