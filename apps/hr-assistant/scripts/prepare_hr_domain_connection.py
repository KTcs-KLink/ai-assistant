"""Connect the existing HR-domain export, preserving all frozen source packages.

Only already-eligible, structurally audited plain articles can join generation.
All remaining HR units stay in a separate read-only review catalog/index.
No model calls, document embeddings, employee DB or external writes occur here.
"""
from collections import Counter
from pathlib import Path
import hashlib,json,re,sqlite3,sys

ROOT=Path(__file__).resolve().parents[1]
WORKSPACE=ROOT.parent
OUT=WORKSPACE/'outputs/klink_hr_domain_connection_20261119'
DATA=OUT/'data'
LEGACY=WORKSPACE/'outputs/klink_hr_ollama_20261111/data'
CORPUS=WORKSPACE/'outputs/kepco_hr_full_20261102/data/reviewed_units.jsonl'
EXPORT=WORKSPACE/'outputs/klink_chunk_inventory_20261112/by-domain/01_인사·근태/units.jsonl'
AUDIT=WORKSPACE/'outputs/klink_hr_source_expansion_20261107/source-manifest-v2.json'
SAFE_FLAGS={'PARENT_JOIN_WHITESPACE_NOT_SOURCE_MAPPED','NO_CHAPTER_STRUCTURE_IN_SOURCE',
            'ARTICLE_NUMBER_RESTART_REVIEW','CIRCLED_PARAGRAPH_SEQUENCE_REVIEW'}
sys.path.insert(0,str(ROOT))
from server.hr_preflight import PRIVATE
from server import hr_source_scope
from audit_hr_source_expansion import mapping_errors

def sha(path):return hr_source_scope.file_sha(path)
def load(path):return json.loads(path.read_text(encoding='utf-8'))
def rows(path):
    with path.open(encoding='utf-8') as stream:
        for line in stream:
            if line.strip():yield json.loads(line)
def write(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def writel(path,values):
    with path.open('w',encoding='utf-8',newline='\n') as stream:
        for value in values:stream.write(json.dumps(value,ensure_ascii=False,sort_keys=True)+'\n')

def additional_holds(row,entry):
    reasons=[]
    if not (row.get('answer_eligible') is True and row.get('decision')=='HR'
            and row.get('source_scope_reviewed') is True and entry.get('answer_eligible') is True):
        reasons.append('EXISTING_ANSWER_GATE_HELD')
    if row.get('kind')!='ARTICLE' or not row.get('searchable'):reasons.append('INCOMPLETE_ARTICLE_OR_FORM')
    if row.get('needs_layout_review'):reasons.append('LAYOUT_REVIEW_REQUIRED')
    if set(row.get('quality_flags',[]))-SAFE_FLAGS:reasons.append('NEW_SOURCE_LAYOUT_OR_BOUNDARY_UNVERIFIED')
    markers=[ord(m[1])-0x245f for m in re.finditer(r'(?m)^\s*([①-⑳])',row['text'])]
    if markers and markers!=list(range(1,len(markers)+1)):reasons.append('PARAGRAPH_SEQUENCE_INCOMPLETE')
    if not entry.get('structural_verified'):reasons.append('SOURCE_MAPPING_UNVERIFIED')
    if PRIVATE.search(row['text']):reasons.append('PRIVATE_DATA_PATTERN')
    return sorted(set(reasons))

def source_view(row):
    text=row['text'];spans=[];start=0
    for line in text.splitlines(keepends=True):
        end=start+len(line)
        if line.strip():spans.append(dict(id=f'S{len(spans)}',start=start,end=end,text=line,citation_eligible=True))
        start=end
    return dict(id=row['id'],title=row['document_title'],section=row['heading_path'],text=text,
        sha256=row['text_sha256'],source_file_sha256=row['source_file_sha256'],version=row['file_version_key'],
        company='KEPCO',employee_scope=row.get('employee_scope') or '원문에 명시된 적용 대상에 한함',
        effective_status=row['effective_status'],human_approved=False,ktcs_applicable=False,
        answer_eligible=True,review_only=False,source_scope_reviewed=True,source_mapping_verified=True,
        original_text_layer_verified=True,source_spans=spans,source_role='policy_article',source_context=None,
        review_status='EXISTING_HR_GATE_AND_FROZEN_PROVENANCE_RECHECKED_NOT_HUMAN',
        review_origin='hr_domain_connection_20261119')

def main():
    if (DATA/'manifest.json').exists():raise SystemExit('Preserve the frozen connection package; choose a new version for another build.')
    DATA.mkdir(parents=True,exist_ok=True)
    export=list(rows(EXPORT));membership={r['id']:r for r in export}
    assert len(export)==len(membership)==796 and not any(r['privacy_hold'] for r in export)
    old=list(rows(LEGACY/'active-sources.jsonl'));old_ids={r['id'] for r in old}
    assert len(old)==len(old_ids)==561
    wanted=set(membership)|old_ids
    original={r['id']:r for r in rows(CORPUS) if r['id'] in wanted}
    assert set(original)==wanted
    audit=load(AUDIT);entries={r['id']:r for r in audit['units']}
    assert all(sha(hr_source_scope.INPUTS[k])==v for k,v in audit['inputs'].items())
    inputs={str(p.relative_to(WORKSPACE)):sha(p) for p in [EXPORT,CORPUS,AUDIT,LEGACY/'manifest.json',LEGACY/'active-sources.jsonl']}
    # Validate the exact local originals and normalized text for this cohort only.
    docs={r['unit_id']:r for r in rows(hr_source_scope.INPUTS['normalized_documents'])}
    normalized={};doc_checks={}
    for uid in sorted({r['unit_id'] for r in original.values()}):
        doc=docs[uid];raw=Path(doc['original_local_path']);norm=hr_source_scope.NORMALIZED/f'{uid}.txt'
        raw_sha=sha(raw);text=norm.read_text(encoding='utf-8')
        assert raw_sha==doc['unit_file_sha256'] and hashlib.sha256(text.encode()).hexdigest()==doc['normalized_text_sha256']
        normalized[uid]=text;doc_checks[uid]=dict(original_sha256=raw_sha,normalized_sha256=doc['normalized_text_sha256'])
    parent_ids={r['parent_id'] for r in original.values()}
    parents={r['parent_id']:r for r in rows(hr_source_scope.INPUTS['parents']) if r['parent_id'] in parent_ids}
    checks={}
    for sid,row in original.items():
        errors=mapping_errors(row,parents.get(row['parent_id']),normalized[row['unit_id']])
        if hashlib.sha256(row['text'].encode()).hexdigest()!=row['text_sha256']:errors.append('TEXT_HASH')
        if row['source_file_sha256']!=doc_checks[row['unit_id']]['original_sha256']:errors.append('DOCUMENT_HASH')
        if sid in membership:
            e=membership[sid]
            if any(e[k]!=row[k] for k in ['text','text_sha256','source_file_sha256','file_version_key','parent_range']):errors.append('DOMAIN_EXPORT_IDENTITY')
        checks[sid]=sorted(set(errors))
    additions=[];held={};catalog=[]
    for sid,record in membership.items():
        row=original[sid]
        reasons=sorted(set(additional_holds(row,entries.get(sid,{}))+checks[sid]))
        if sid in old_ids:
            assert not checks[sid] and not PRIVATE.search(row['text'])
            status='existing_answer'
        elif not reasons:
            additions.append(source_view(row));status='new_answer'
        else:held[sid]=reasons;status='review_only'
        catalog.append(dict(id=sid,title=row['document_title'],section=row['heading_path'],
            text_sha256=row['text_sha256'],source_file_sha256=row['source_file_sha256'],version=row['file_version_key'],
            unit_id=row['unit_id'],status=status,hold_reasons=reasons if status=='review_only' else [],
            source_mapping_verified=not checks[sid],existing_search_windows=record['existing_search_windows'],
            domain_scope=record['scope_decision'],direct_paths=record['direct_paths'],related_paths=record['related_paths'],
            company='KEPCO',human_approved=False,ktcs_applicable=False))
    assert len(additions)==39 and len(held)==256
    active=old+sorted(additions,key=lambda r:r['id']);active_ids={s['id'] for s in active}
    assert len(active)==len(active_ids)==600 and old_ids<=active_ids and not active_ids&set(held)
    windows=list(rows(hr_source_scope.INPUTS['windows']))
    selected=[w for w in windows if w['unit_record_id'] in active_ids]
    assert {w['unit_record_id'] for w in selected}==active_ids
    review=[]
    for w in windows:
        sid=w['unit_record_id']
        if sid not in held or checks[sid] or PRIVATE.search(original[sid]['text']):continue
        row=original[sid];text=row['text'][w['start']:w['end']]
        assert hashlib.sha256(text.encode()).hexdigest()==w['text_sha256'] and w['source_file_sha256']==row['source_file_sha256']
        review.append(dict(id=sid,title=row['document_title'],section=row['heading_path'],text=text,
            window_id=w['id'],source_range=[w['start'],w['end']],hold_reasons=held[sid],
            domain_label='HR' if membership[sid]['scope_decision']=='IN_SCOPE' else 'MIXED',
            needs_layout_review=bool(row['needs_layout_review']),source_scope_decision=row['decision']))
    indexed={r['id'] for r in review}
    writel(DATA/'active-sources.jsonl',active);writel(DATA/'new-sources.jsonl',additions)
    writel(DATA/'connection-catalog.jsonl',catalog);writel(DATA/'review-windows.jsonl',review)
    write(DATA/'source-proofs.json',dict(documents=doc_checks,mapping_errors=checks,protected_inputs=inputs))
    db=sqlite3.connect(DATA/'review-search.sqlite3')
    with db:
        db.execute('CREATE VIRTUAL TABLE excerpts USING fts5(terms, record UNINDEXED)')
        from server.hr_evidence import tokens
        db.executemany('INSERT INTO excerpts VALUES (?,?)',((' '.join(tokens(r['title']+' '+r['section']+' '+r['text'])),json.dumps(r,ensure_ascii=False)) for r in review))
        db.execute("INSERT INTO excerpts(excerpts) VALUES ('optimize')")
    db.close()
    summary=dict(state='LOCAL_HR_DOMAIN_CONNECTED',domain_chunks=796,domain_documents=len({r['unit_id'] for r in export}),
        existing_domain_answer_sources=len(old_ids&set(membership)),domain_answer_sources=len(active_ids&set(membership)),
        compatibility_kept_sources=len(old_ids-set(membership)),prior_active=561,active_sources=600,new_active_sources=39,
        baseline_structure_holds=0,remaining_inactive=256,review_indexed_sources=len(indexed),review_windows=len(review),
        review_catalog_only_sources=len(held)-len(indexed),vector_windows=len(selected),document_reembedding=0,
        new_model_calls=0,source_body_modified=False,human_approved=False,ktcs_applicable=False,
        source_currentness_verified=False,supabase_ingestion='HOLD',external_database_writes=0)
    write(DATA/'summary.json',summary)
    files=['active-sources.jsonl','new-sources.jsonl','connection-catalog.jsonl','review-windows.jsonl','source-proofs.json','review-search.sqlite3','summary.json']
    manifest=dict(schema='klink-hr-domain-connection-v1',company='KEPCO',profile='integrated-hr-domain-20261119-v1',
        baseline_manifest_sha256=sha(LEGACY/'manifest.json'),baseline_active_sha256=sha(LEGACY/'active-sources.jsonl'),
        counts=summary,inputs=inputs,package_files={name:sha(DATA/name) for name in files},
        human_approved=False,ktcs_applicable=False,supabase_ingestion='HOLD')
    write(DATA/'manifest.json',manifest)
    print(json.dumps(dict(**summary,manifest_sha256=sha(DATA/'manifest.json')),ensure_ascii=False))

if __name__=='__main__':main()
