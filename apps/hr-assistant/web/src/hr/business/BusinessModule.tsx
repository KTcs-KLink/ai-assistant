import { publicFormLabel } from '../publicForm';
import { lazy, Suspense, useCallback, useEffect, useRef, useState, type Ref } from 'react';
import { ArrowRight, CheckCheck, ClipboardList, FileCheck2, FileText, FolderPlus, Inbox, Plus, RefreshCw, ShieldCheck, X } from 'lucide-react';
import { control, ControlError } from '../operations';
import { WorkspaceDialog } from '../HrWorkspaceShell';
import { API, dateTime, FREQUENCY, PRIVACY, STATES, today, type Actor, type Catalog, type Document, type Draft, type Folder, type Workspace } from './types';
import BusinessTemplates from './BusinessTemplates';
import type { BusinessStart } from '../chatWorkspaceCommands';
import type { ApprovalFormDraft, FormDraftEditor } from '../formDraft';
import { HrDocumentsNavigation, type BusinessView } from '../HrDocumentsNavigation';
import { useWorkspaceParams } from '../workspaceNavigation';
import './business.css';
const BusinessEditor = lazy(() => import('./BusinessEditor'));

const FILTERS = [{id:'all',label:'전체 문서'},{id:'todo',label:'내 결재 차례'},{id:'mine',label:'내가 기안한 문서'},{id:'draft',label:'임시저장'},{id:'approved',label:'승인 완료'},{id:'returned',label:'반려·보완'}];
export default function BusinessModule({ inChat = false, start, templateName, prepared, formDraftRef }: {
  inChat?: boolean; start?: BusinessStart; templateName?: string;
  prepared?: ApprovalFormDraft; formDraftRef?: Ref<FormDraftEditor>;
}) {
  const [params,setParams] = useWorkspaceParams();
  const view = params.get('view');
  const tab = view === 'templates' || view === 'reports' ? view : 'approvals';
  const [catalog,setCatalog]=useState<Catalog|null>(null),[actor,setActor]=useState<Actor|null>(null),[workspace,setWorkspace]=useState<Workspace>({documents:[],folders:[]});
  const [loading,setLoading]=useState(true),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const [draft,setDraft]=useState<Draft|null>(()=>prepared
    ? {template_id:prepared.template_id,kind:'approval',chatFields:prepared.fields}
    : null),[picker,setPicker]=useState(start==='draft' && !templateName),
    [newFolder,setNewFolder]=useState(start==='plan'),[filter,setFilter]=useState(start==='todo' ? 'todo' : 'all'),[query,setQuery]=useState('');
  const generation=useRef(0);
  const reload=useCallback(async()=>{
    const id=++generation.current;
    const [cat,session,data]=await Promise.all([control<Catalog>(API+'/catalog'),control<{actor:Actor}>(API+'/session'),control<Workspace>(API+'/workspace')]);
    if(id!==generation.current)return;
    if(cat.mode!=='LOCAL_MOCK'||cat.database_ingestion!=='HOLD')throw new Error('업무 시연 서비스의 연결 상태를 확인해 주세요.');
    setCatalog(cat);setActor(session.actor);setWorkspace(data);
    return cat;
  },[]);
  useEffect(()=>{
    let active=true;
    (async()=>{
      try{
        try{await control(API+'/session');}catch(e){if(!(e instanceof ControlError)||e.status!==401)throw e;await control(API+'/demo-session','POST',{actor_id:'writer'});}
        if(active){
          const loaded=await reload();
          if(active && start==='draft' && templateName && loaded){
            const normalize = (name: string) => name.normalize('NFKC').replace(/[\s·ㆍ/]/g,'');
            const requested=normalize(templateName).replace(/^(?:전자결재로|업무서식)/,'');
            const template=loaded.templates.find(item=>normalize(item.title)===requested);
            if(template)setDraft({template_id:template.id,kind:'approval'});
            else setPicker(true);
          }
        }
      }catch(e){if(active)setError(e instanceof Error?e.message:'업무 서비스를 불러오지 못했습니다.');}
      finally{if(active)setLoading(false);}
    })();
    return()=>{active=false;generation.current++;};
  },[reload, start, templateName]);
  async function perform<T>(task:()=>Promise<T>,message='') {
    setBusy(true);setError('');setNotice('');
    try{const result=await task();await reload();if(message)setNotice(message);return result;}
    catch(e){setError(e instanceof Error?e.message:'처리하지 못했습니다.');return undefined;}
    finally{setBusy(false);}
  }
  function navigate(view: BusinessView, doc?: string) {
    setDraft(null);
    setPicker(false);
    setParams(doc ? {view, doc} : {view});
  }
  const selected=workspace.documents.find(d=>d.id===params.get('doc'));
  const editorTemplate=catalog?.templates.find(t=>t.id===(selected?.template_id??draft?.template_id));
  const approvals=workspace.documents.filter(d=>d.kind==='approval');
  const list=approvals.filter(d=>(filter==='all'||filter==='todo'&&d.can_approve||filter==='mine'&&d.owner===actor?.id||d.status===filter)&&(!query||d.title.toLocaleLowerCase().includes(query.toLocaleLowerCase())));
  const actorName=(id:string)=>catalog?.actors.find(a=>a.id===id)?.name??id;
  const className = inChat ? 'bw-module' : 'bw-module bw-workspace-page';
  const navigation = <HrDocumentsNavigation section={tab} onBusinessView={navigate} inChat={inChat} busy={busy}/>;
  if (loading || !catalog || !actor) return <section className={className}>
    {navigation}
    {loading ? <div className="bw-loading" role="status"><RefreshCw size={24}/>업무 공간을 준비하고 있습니다.</div>
      : <div className="bw-loading"><h2>업무 서비스를 확인해 주세요</h2><p role="alert">{error}</p><button className="bw-primary" onClick={()=>window.location.reload()}>다시 연결</button></div>}
  </section>;
  return <section className={className} aria-busy={busy}>
    {navigation}
    <div className="bw-boundary">
      <span><ShieldCheck size={17}/><strong>로컬 시연</strong> 가상 직원·결재 기록 · 회사 결재 미연결</span>
      <div className="bw-boundary-controls">
        <label>현재 시연 역할
          <select aria-label="현재 시연 역할" value={actor.id} disabled={busy||!!selected||!!draft} onChange={e=>void perform(async()=>{await control(API+'/demo-session','POST',{actor_id:e.target.value});},'시연 역할을 변경했습니다.')}>
            {catalog.actors.filter(a=>!catalog.switchable_actors || catalog.switchable_actors.includes(a.id)).map(a=><option key={a.id} value={a.id}>{a.title} · {a.name}</option>)}
          </select>
        </label>
        <button type="button" className="bw-quiet" disabled={busy} aria-label="업무 목록 새로고침" onClick={()=>{navigate(tab);void perform(async()=>{});}}>
          <RefreshCw size={16}/>
        </button>
      </div>
    </div>
    {error&&<div className="bw-error" role="alert"><span>{error}</span><button aria-label="오류 닫기" onClick={()=>setError('')}><X size={16}/></button></div>}
    {notice&&<div className="bw-success" role="status"><CheckCheck size={17}/>{notice}</div>}
    {(selected||draft)&&editorTemplate?<Suspense fallback={<p role="status">서식을 준비하고 있습니다.</p>}><BusinessEditor key={editorTemplate.id} template={editorTemplate} doc={selected} draft={draft} actors={catalog.actors} actor={actor} busy={busy}
      close={()=>navigate(tab)} execute={perform} formDraftRef={formDraftRef} onSaved={d=>{setParams({view:tab,doc:d.id});}}/></Suspense>:
      params.get('doc')?<div className="bw-empty"><ShieldCheck size={30}/><h2>열람할 수 있는 문서가 없습니다</h2><p>현재 역할의 열람 범위와 접속 상태를 확인해 주세요.</p><button onClick={()=>navigate(tab)}>목록으로</button></div>:
      tab==='templates'?<BusinessTemplates catalog={catalog} onSelect={template=>{setDraft({template_id:template.id,kind:'approval'});setParams({view:'approvals'});}}/>:
      tab==='reports'?<>
        <div className="bw-section-head"><div><h2>보고 계획과 제출 현황</h2><p>업무 목적에 맞춰 주기와 담당자를 정하고, 회차별 제출을 확인합니다.</p></div><button className="bw-primary" onClick={()=>setNewFolder(true)}><FolderPlus size={17}/>보고 계획 만들기</button></div>
        <div className="bw-reports">{workspace.folders.map(folder=><ReportFolder key={folder.id} folder={folder} actor={actor} actors={catalog.actors} documents={workspace.documents} busy={busy} manage={changes=>perform(()=>control(API+'/folders/'+folder.id,'PATCH',{revision:folder.revision,...changes}),'보고서 설정을 저장했습니다.')}
          generate={()=>perform(()=>control(API+'/folders/'+folder.id+'/generate','POST',{revision:folder.revision,through:today()}),'오늘까지의 회차를 확인했습니다.')}
          write={occurrence=>{const existing=workspace.documents.find(d=>d.folder_id===folder.id&&d.occurrence===occurrence&&d.owner===actor.id);if(existing)navigate('reports',existing.id);else setDraft({kind:'report',folder_id:folder.id,occurrence,template_id:folder.template_id});}}
          open={id=>navigate('reports',id)}/>)}{!workspace.folders.length&&<div className="bw-empty"><ClipboardList size={36}/><h3>함께 확인할 보고를 만들어 보세요</h3><p>보고양식, 주기, 보고자와 공개 범위를 설정하면 시작할 수 있습니다.</p><button className="bw-secondary" onClick={()=>setNewFolder(true)}>첫 보고서 추가</button></div>}</div>
        <p className="bw-footnote">정기 회차는 운영자가 ‘오늘까지 회차 생성’을 눌러 만듭니다. 무인 자동 생성·외부 알림은 연결 전입니다.</p>
      </>:<>
        <div className="bw-stats">{[{label:'내 결재 차례',value:approvals.filter(d=>d.can_approve).length,icon:Inbox,filter:'todo'},{label:'결재 진행 중',value:approvals.filter(d=>d.status==='pending').length,icon:FileCheck2,filter:'all'},{label:'승인 완료',value:approvals.filter(d=>d.status==='approved').length,icon:CheckCheck,filter:'approved'},{label:'임시저장',value:approvals.filter(d=>d.status==='draft').length,icon:FileText,filter:'draft'}].map(({label,value,icon:Icon,filter:f})=><button key={label} onClick={()=>setFilter(f)}><span><Icon size={18}/>{label}</span><strong>{value}<small>건</small></strong></button>)}</div>
        <div className="bw-section-head"><div><h2>결재 문서함</h2><p>현재 역할에 공개된 문서와 결재할 문서입니다.</p></div><button className="bw-primary" onClick={()=>setPicker(true)}><Plus size={18}/>새 문서 기안</button></div>
        <div className="bw-list-tools"><div className="bw-filters">{FILTERS.map(f=><button key={f.id} aria-pressed={filter===f.id} onClick={()=>setFilter(f.id)}>{f.label}</button>)}</div><input aria-label="문서 제목 검색" placeholder="문서 제목 검색" value={query} onChange={e=>setQuery(e.target.value)} maxLength={120}/></div>
        <div className="bw-table-wrap"><table className="bw-table"><thead><tr><th>문서 제목</th><th>기안자</th><th>진행 상태</th><th>최근 변경</th></tr></thead><tbody>{list.map(d=><tr key={d.id}><td><button className="bw-doc-link" onClick={()=>navigate('approvals',d.id)}>{d.title}</button><small>{catalog.templates.find(t=>t.id===d.template_id)?.title} · {d.id.slice(0,8).toUpperCase()}</small></td><td>{actorName(d.owner)}</td><td><span className={'bw-status '+d.status}>{STATES[d.status]}</span>{d.status==='pending'&&<small>{d.step+1}차 · {actorName(d.reviewers[d.step])}</small>}</td><td>{dateTime(d.updated_at)}</td></tr>)}</tbody></table>{!list.length&&<div className="bw-empty"><Inbox size={34}/><h3>아직 표시할 문서가 없습니다</h3><p>새 문서를 기안하거나 다른 시연 역할의 문서함을 확인하세요.</p></div>}</div>
      </>}
    <footer className="bw-module-footer"><span>공개 참고 서식 · 가상 직원 · 로컬 저장 · <a href="/notices/pdf-runtime/index.html" target="_blank" rel="noreferrer">PDF·폰트 이용 조건</a></span><details><summary>연결 상태</summary>실제 KTCS 사규·공식 서식 승인, SSO, ERP·결재 시스템 미연결. 데이터베이스 적재 HOLD. 이 모듈의 GPT 호출은 없습니다.</details></footer>
    {picker&&<WorkspaceDialog title="업무 서식 선택" close={()=>setPicker(false)} className="bw-dialog"><div className="bw-picker">{catalog.templates.map(t=><button key={t.id} onClick={()=>{setPicker(false);setDraft({template_id:t.id,kind:'approval'});}}><FileText size={24}/><strong>{t.title}</strong><span>{t.public_form ? publicFormLabel(t.public_form) : (t.source.provenance === 'PUBLIC_STATUTORY_FORM' && !t.source.reference_only ? '공개 법령 서식' : 'K:LINK 작성 양식')}</span><ArrowRight size={17}/></button>)}</div></WorkspaceDialog>}
    {newFolder&&<FolderDialog actor={actor} catalog={catalog} busy={busy} close={()=>setNewFolder(false)} create={async body=>{const result=await perform(()=>control(API+'/folders','POST',body),'보고서함을 만들었습니다. 회차를 생성해 보고를 시작하세요.');if(result)setNewFolder(false);}}/>}
  </section>;
}

function FolderDialog({actor,catalog,busy,close,create}:{actor:Actor;catalog:Catalog;busy:boolean;close:()=>void;create:(body:unknown)=>Promise<void>}) {
  const [reporters,setReporters]=useState([actor.id]),[references,setReferences]=useState<string[]>([]);
  return <WorkspaceDialog title="보고 계획 만들기" close={close} className="bw-dialog"><form className="bw-folder-form" onSubmit={e=>{e.preventDefault();const values=new FormData(e.currentTarget);void create({...Object.fromEntries(values),reporters,references});}}>
    <h3 className="bw-plan-step">1. 보고 목적</h3>
    <label>보고서 제목<input name="title" required maxLength={80} placeholder="예: 인사팀 주간 업무보고"/></label><label>설명<textarea name="description" maxLength={500} rows={2}/></label>
    <h3 className="bw-plan-step">2. 양식과 일정</h3>
    <div className="bw-fields-grid"><label>사용할 양식<select name="template_id" defaultValue="weekly">{catalog.templates.map(t=><option key={t.id} value={t.id}>{t.title}</option>)}</select></label><label>제출 주기<select name="frequency" defaultValue="weekly">{Object.entries(FREQUENCY).map(([v,l])=><option key={v} value={v}>{l}</option>)}</select></label><label>첫 보고일<input type="date" name="start_date" defaultValue={today()} required/></label></div>
    <fieldset><legend>3. 작성 담당자 · {reporters.length}명</legend><div className="bw-people">{catalog.actors.map(a=><label key={a.id}><input type="checkbox" checked={reporters.includes(a.id)} onChange={e=>setReporters(old=>e.target.checked?[...old,a.id]:old.filter(id=>id!==a.id))}/>{a.name} · {a.title}</label>)}</div></fieldset>
    <h3 className="bw-plan-step">4. 제출 후 열람 권한</h3><label>담당자 간 열람 범위<select name="privacy" defaultValue="self">{Object.entries(PRIVACY).map(([v,l])=><option key={v} value={v}>{l}</option>)}</select></label>
    <fieldset><legend>추가 열람 담당자 · {references.length}명</legend><div className="bw-people">{catalog.actors.map(a=><label key={a.id}><input type="checkbox" checked={references.includes(a.id)} onChange={e=>setReferences(old=>e.target.checked?[...old,a.id]:old.filter(id=>id!==a.id))}/>{a.name}</label>)}</div></fieldset><p className="bw-hint">운영자 {actor.name}과 추가 열람 담당자는 제출된 모든 보고를 열람합니다. 작성 중인 문서는 작성자만 열람합니다.</p>
    <footer><button type="button" className="bw-quiet" onClick={close}>취소</button><button className="bw-primary" disabled={busy||!reporters.length}>계획 저장</button></footer></form></WorkspaceDialog>;
}

function ReportFolder({folder,actor,actors,documents,busy,manage,generate,write,open}:{folder:Folder;actor:Actor;actors:Actor[];documents:Document[];busy:boolean;manage:(changes:{paused:boolean;privacy:string})=>Promise<unknown>;generate:()=>Promise<unknown>;write:(occurrence:string)=>void;open:(id:string)=>void}) {
  const [occurrence,setOccurrence]=useState('');
  const current=folder.occurrences.includes(occurrence)?occurrence:folder.occurrences.at(-1)||'';
  const docs=documents.filter(d=>d.folder_id===folder.id&&d.occurrence===current),done=folder.completion[current]||[];
  const name=(id:string)=>actors.find(a=>a.id===id)?.name??id;
  return <article className="bw-report-card"><header><div><span className="bw-source-badge mock">{FREQUENCY[folder.frequency]} 보고 · {PRIVACY[folder.privacy]}</span><h3>{folder.title}</h3><p>{folder.description||'등록된 설명이 없습니다.'}</p></div><span className={'bw-status '+(folder.paused?'returned':'published')}>{folder.paused?'중지':'운영 중'}</span></header><div className="bw-report-meta"><span>운영자 {name(folder.operator)}</span><span>보고자 {folder.reporters.map(name).join(', ')}</span><span>참조 {folder.references.length?folder.references.map(name).join(', '):'없음'}</span></div>
    {folder.can_manage&&<div className="bw-report-controls"><button className="bw-secondary" disabled={busy||folder.paused} onClick={()=>void generate()}>오늘까지 회차 생성</button><label>공개 범위<select aria-label={folder.title+' 공개 범위'} value={folder.privacy} disabled={busy} onChange={e=>void manage({paused:folder.paused,privacy:e.target.value})}>{Object.entries(PRIVACY).map(([v,l])=><option key={v} value={v}>{l}</option>)}</select></label><button className="bw-quiet" disabled={busy} onClick={()=>void manage({paused:!folder.paused,privacy:folder.privacy})}>{folder.paused?'운영 재개':'보고서 중지'}</button></div>}
    <div className="bw-occurrence"><label>보고 회차<select aria-label={folder.title+' 보고 회차'} value={current} disabled={!folder.occurrences.length} onChange={e=>setOccurrence(e.target.value)}>{!folder.occurrences.length&&<option value="">운영자가 회차를 생성하면 시작됩니다</option>}{folder.occurrences.map((d,i)=><option key={d} value={d}>제 {i+1}회차 · {d}</option>)}</select></label><span>{folder.privacy==='self'&&!folder.can_manage&&!folder.references.includes(actor.id)?`내 보고 ${done.includes(actor.id)?'제출 완료':'미제출'}`:`제출 ${done.length} / ${folder.reporters.length}명`}</span>{folder.can_write&&<button className="bw-primary" disabled={busy||!current} onClick={()=>write(current)}>{docs.some(d=>d.owner===actor.id)?'내 보고 열기':'보고 작성'}<ArrowRight size={15}/></button>}</div>
    {docs.length>0&&<ul className="bw-report-docs">{docs.map(d=><li key={d.id}><button onClick={()=>open(d.id)}>{d.title}</button><span>{name(d.owner)}</span><span className={'bw-status '+d.status}>{STATES[d.status]}</span></li>)}</ul>}
  </article>;
}
