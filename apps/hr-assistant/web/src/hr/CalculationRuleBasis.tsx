import {useEffect,useState,type ReactNode} from 'react'
import type {CalculationRuleBasis as RuleBasis,CalculationRuleSource} from '../calculations/chatCalculation'
import './calculation-rule-basis.css'

type SourceSummary={id:string;title:string;section:string}

export function CalculationRuleBasis({basis,referenceOnly=false,title,compact=false,additionalSources=[],children}:{basis:RuleBasis;referenceOnly?:boolean;title?:string;compact?:boolean;additionalSources?:SourceSummary[];children?:ReactNode}) {
  const [selected,setSelected]=useState<string|null>(null)
  const [source,setSource]=useState<CalculationRuleSource|null>(null)
  const [error,setError]=useState('')
  const [loading,setLoading]=useState(false)
  const sourceList=[...new Map([...additionalSources,...basis.sources].map(item=>[item.id,item])).values()]
  const publicStatute=basis.source_mode==='PUBLIC_STATUTE_DEMO'
  useEffect(()=>{
    setSource(null);setError('');setLoading(false)
    if(publicStatute||!selected)return
    const expected=basis.sources.find(item=>item.id===selected)
    if(!expected)return
    const controller=new AbortController()
    setLoading(true)
    void fetch(expected.source_url,{signal:controller.signal,cache:'no-store'}).then(async response=>{
      if(!response.ok)throw new Error('원문 연결을 다시 확인해야 해요.')
      const value:CalculationRuleSource=await response.json()
      const bytes=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(value.text))
      const hash=[...new Uint8Array(bytes)].map(n=>n.toString(16).padStart(2,'0')).join('')
      if(value.id!==expected.id || value.text_sha256!==expected.text_sha256 || value.source_file_sha256!==expected.source_file_sha256 || hash!==value.text_sha256)
        throw new Error('계산에 적용한 근거와 조회한 원문 버전이 달라요. 다시 계산해 주세요.')
      if(!controller.signal.aborted)setSource(value)
    }).catch(problem=>{if(!controller.signal.aborted)setError(problem instanceof Error?problem.message:'원문을 불러오지 못했어요.')})
      .finally(()=>{if(!controller.signal.aborted)setLoading(false)})
    return ()=>controller.abort()
  },[selected,basis.revision,basis.sources,publicStatute])
  if(publicStatute) return <details className="chat-rule-basis">
    <summary>{title??'공개 법령 계산 근거'}</summary>
    <p>{basis.notice}</p>
    <ul className="chat-rule-source-list">{basis.sources.filter(item=>item.source_url.startsWith('https://www.law.go.kr/법령/')).map(item=>
      <li key={item.id}><a href={item.source_url} target="_blank" rel="noreferrer">{item.title} {item.section}</a></li>)}</ul>
    {children}
  </details>
  return <details className="chat-rule-basis">
    <summary>{title??(referenceOnly?'연차수당 보상 조건 원문':'청크에서 읽어 적용한 계산 기준')}</summary>
    {compact && !!sourceList.length && <p><strong>규정 원문</strong></p>}
    {compact&&<ul className="chat-rule-source-list">{sourceList.map(item=><li key={item.id}>{basis.sources.some(source=>source.id===item.id)?<button type="button" aria-expanded={selected===item.id} aria-label={`${item.title} ${item.section} 원문 보기`} onClick={()=>setSelected(item.id)}><strong>{item.title}</strong><span>{item.section}</span></button>:<div><strong>{item.title}</strong><span>{item.section}</span></div>}</li>)}</ul>}
    {!compact&&<p className="chat-table-hint">{referenceOnly?'한국전력 공개자료의 보상 조건입니다. 개인별 실제 지급 여부는 별도 확인이 필요합니다.':'보존된 규정 청크와 원본 표를 대조해 읽은 기준입니다. 직원의 임금·근태 값과 구분해 적용합니다.'}</p>}
    {!compact&&basis.application_note&&<p>{basis.application_note}</p>}
    {!compact&&!!basis.parameters.length&&<div className="chat-table-scroll"><table className="chat-rule-table"><caption>규정 청크 계산 기준</caption><thead><tr><th scope="col">기준</th><th scope="col">읽은 값</th><th scope="col">근거</th></tr></thead>
      <tbody>{basis.parameters.map(item=><tr key={item.key}><th scope="row">{item.label}</th><td>{item.value}{item.unit}</td><td><button type="button" aria-expanded={selected===item.source_ids[0]} onClick={()=>setSelected(item.source_ids[0])} aria-label={`${item.label} 근거 원문 보기`}>원문 보기</button></td></tr>)}</tbody></table></div>}
    {!compact&&<div className="chat-rule-condition-links">{basis.sources.filter(item=>item.id==='wage_scope'||item.id==='cash_conditions').map(item=><button type="button" key={item.id} onClick={()=>setSelected(item.id)}>{item.id==='wage_scope'?'통상임금 포함·제외 조건':'연차수당 보상 조건'} 원문 보기</button>)}</div>}
    {children}
    {loading&&<p role="status">계산에 연결한 원문을 확인하고 있어요.</p>}
    {error&&<p role="alert">{error}</p>}
    {source&&<section className="chat-rule-source" aria-label="계산 기준 원문"><h4>{source.title} · {source.section}</h4>
      {!compact&&<p className="chat-table-hint">{referenceOnly?'원본 PDF에서 확인한 연차수당 보상 조건입니다.':source.origin_type==='ACTIVE_HR_CHUNK'?'답변 허용 청크의 본문입니다.':'원본 PDF의 행·열을 대조한 계산 전용 근거입니다. 일반 규정 답변의 허용 범위는 변경하지 않았습니다.'}</p>}
      <div className="chat-rule-source-text" tabIndex={0}>{source.text}</div>
      {!compact&&<p className="chat-rule-ids">연결 청크: {source.origin_chunk_ids.join(' · ')}<br/>본문 SHA256: {source.text_sha256}<br/>원본 SHA256: {source.source_file_sha256}</p>}
      {source.original_url&&<a href={source.original_url+(source.native_layout?.page?`#page=${source.native_layout.page}`:'')} target="_blank" rel="noreferrer">원본 PDF{source.native_layout?.page?` ${source.native_layout.page}쪽`:''} 열기</a>}
    </section>}
    {!compact&&<small>계산 기준 버전: {basis.version} · {basis.revision.slice(0,12)}<br/>한국전력 공개 참고 규정입니다. KTCS 적용·현행성·실제 지급 여부는 확인 전입니다.</small>}
  </details>
}
