"""Build a new immutable connection package; never overwrite the 600-source one."""
from pathlib import Path
import hashlib,json,shutil,sqlite3,sys
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'scripts'))
from server import hr_domain_connection as previous,hr_source_scope as scope
from prepare_hr_domain_connection import rows,write,writel,source_view
OUT=ROOT.parent/'outputs/klink_hr_review_expansion_20261119';DATA=OUT/'data'

def main():
    if (DATA/'manifest.json').exists():raise SystemExit('Use a new version; the package is frozen.')
    DATA.mkdir(exist_ok=True)
    audit=json.loads((OUT/'review-audit.json').read_text(encoding='utf-8'))
    reviewed={r['id']:r for r in audit['records']};released={sid for sid,r in reviewed.items() if r['status']=='release'}
    assert len(reviewed)==256 and len(released)==105
    canonical={r['id']:r for r in rows(scope.INPUTS['reviewed_units']) if r['id'] in reviewed}
    old=list(rows(previous.DATA/'active-sources.jsonl'));old_ids={r['id'] for r in old}
    assert len(old)==600 and not old_ids&released
    additions=[]
    for sid in sorted(released):
        record=reviewed[sid];original=canonical[sid]
        assert not record['reasons'] and not record['mapping_errors'] and record['native_checks'] and all(c['passed'] for c in record['native_checks'])
        assert original['text_sha256']==record['text_sha256'] and original['source_file_sha256']==record['source_file_sha256']
        source=source_view(original)
        source.update(review_origin='hr_native_review_20261119',review_status='CODEX_NATIVE_RECORD_AND_SOURCE_CONTENT_CHECKED_NOT_HUMAN',
                      question_scope_guard=record['scope_guard'])
        additions.append(source)
    active=old+additions;active_ids={r['id'] for r in active};catalog=list(rows(previous.DATA/'connection-catalog.jsonl'))
    for row in catalog:
        if row['id'] not in reviewed:continue
        record=reviewed[row['id']]
        row['previous_hold_reasons']=row['hold_reasons'];row['native_review_status']=record['status']
        row['review_note']=record['review_note']
        if row['id'] in released:
            row.update(status='recovered_answer',hold_reasons=[],question_scope_guard=record['scope_guard'])
        else:row['hold_reasons']=record['reasons']
    held={r['id'] for r in catalog if r['status']=='review_only'}
    assert len(held)==151 and len(active_ids)==705 and not held&active_ids
    review=[r for r in rows(previous.DATA/'review-windows.jsonl') if r['id'] in held]
    for r in review:r['hold_reasons']=reviewed[r['id']]['reasons']
    windows=[w for w in rows(scope.INPUTS['windows']) if w['unit_record_id'] in active_ids]
    missing=active_ids-{w['unit_record_id'] for w in windows}
    assert missing=={'HF-6c59cff262bbf9907bc4b8be2b24'}
    from server import hr_vectors
    health=hr_vectors.request('/health')
    assert health['ready'] is True and health['numeric_reference_state']=='PASSED' and health['parameter_readback_passed'] is True
    supplemental=[];vectors=[]
    for sid in sorted(missing):
        s=next(s for s in active if s['id']==sid)
        retrieval=s['title']+' > '+s['section']+'\n'+s['text']
        result=hr_vectors.request('/embed',dict(text=retrieval))
        vector=np.asarray(result['vector'],dtype=np.float32)
        assert vector.shape==(1024,) and np.isfinite(vector).all() and abs(np.linalg.norm(vector)-1)<1e-4
        vectors.append(vector)
        supplemental.append(dict(id='HRR-'+hashlib.sha256(retrieval.encode()).hexdigest()[:24],unit_record_id=sid,
            start=0,end=len(s['text']),text_sha256=s['sha256'],source_file_sha256=s['source_file_sha256'],
            retrieval_text=retrieval,retrieval_text_sha256=hashlib.sha256(retrieval.encode()).hexdigest(),retrieval_only=True))
    writel(DATA/'supplemental-windows.jsonl',supplemental)
    np.save(DATA/'supplemental-vectors.npy',np.asarray(vectors,dtype=np.float32),allow_pickle=False)
    write(DATA/'supplemental-vector-metadata.json',dict(model=hr_vectors.MODEL,revision=hr_vectors.REVISION,
        weights_sha256=hr_vectors.WEIGHTS,dimension=1024,normalized=True,truncation=False,
        vectors_sha256=scope.file_sha(DATA/'supplemental-vectors.npy'),ids=[w['id'] for w in supplemental],
        windows_sha256=scope.file_sha(DATA/'supplemental-windows.jsonl'),encoder_identity_checked=True,
        source_only=True,question_or_answer_indexing=False))
    indexed={w['id'] for w in review}
    counts=dict(state='LOCAL_HR_NATIVE_REVIEW_CONNECTED',domain_chunks=796,domain_documents=43,
        existing_domain_answer_sources=540,domain_answer_sources=645,compatibility_kept_sources=60,
        prior_active=600,active_sources=705,new_active_sources=105,reviewed_hold_sources=256,
        baseline_structure_holds=0,remaining_inactive=151,review_indexed_sources=len(indexed),
        review_windows=len(review),review_catalog_only_sources=151-len(indexed),vector_windows=len(windows)+len(supplemental),
        reused_vector_windows=len(windows),new_document_embeddings=1,
        document_reembedding=0,new_model_calls=0,source_body_modified=False,human_approved=False,ktcs_applicable=False,
        source_currentness_verified=False,supabase_ingestion='HOLD',external_database_writes=0)
    writel(DATA/'active-sources.jsonl',active);writel(DATA/'new-sources.jsonl',additions)
    writel(DATA/'connection-catalog.jsonl',catalog);writel(DATA/'review-windows.jsonl',review)
    shutil.copy2(OUT/'review-audit.json',DATA/'review-audit.json')
    db=sqlite3.connect(DATA/'review-search.sqlite3')
    with db:
        from server.hr_evidence import tokens
        db.execute('CREATE VIRTUAL TABLE excerpts USING fts5(terms,record UNINDEXED)')
        db.executemany('INSERT INTO excerpts VALUES (?,?)',((' '.join(tokens(r['title']+' '+r['section']+' '+r['text'])),json.dumps(r,ensure_ascii=False)) for r in review))
        db.execute("INSERT INTO excerpts(excerpts) VALUES ('optimize')")
    db.close();write(DATA/'summary.json',counts)
    files=['active-sources.jsonl','new-sources.jsonl','connection-catalog.jsonl','review-windows.jsonl','review-audit.json','review-search.sqlite3','summary.json',
           'supplemental-windows.jsonl','supplemental-vectors.npy','supplemental-vector-metadata.json']
    inputs={**audit['protected_inputs'],str((OUT/'review-audit.json').relative_to(ROOT.parent)):scope.file_sha(OUT/'review-audit.json'),
        str((scope.NORMALIZED_ROOT/'data/block_map.jsonl').relative_to(ROOT.parent)):audit['source_block_map_sha256']}
    manifest=dict(schema='klink-hr-native-review-connection-v1',company='KEPCO',profile='integrated-hr-reviewed-20261119-v2',
        prior_manifest_sha256=previous.MANIFEST_SHA,counts=counts,inputs=inputs,
        package_files={name:scope.file_sha(DATA/name) for name in files},human_approved=False,ktcs_applicable=False,supabase_ingestion='HOLD')
    write(DATA/'manifest.json',manifest)
    print(json.dumps(dict(**counts,manifest_sha256=scope.file_sha(DATA/'manifest.json')),ensure_ascii=False))

if __name__=='__main__':main()
