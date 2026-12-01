"""Pinned release of individually rechecked HR review-only sources."""
from contextlib import closing
from functools import lru_cache
import hashlib,json,os,re,sqlite3
from pathlib import Path
from . import hr_domain_connection as previous

WORKSPACE=previous.WORKSPACE
OUT=WORKSPACE/'outputs/klink_hr_review_expansion_20261119';DATA=OUT/'data'
PROFILE='integrated-hr-reviewed-20261119-v2'
MANIFEST_SHA='0905540908f9a927d83d90fb49bc1338e33d3bbc3fe433ac3d0623e3ee5e4a59'
GUARDS={'general_hr':None,'executive':r'임원|사장|상임감사위원|상임이사',
    'audit_staff':r'감사|순환대상','grade5':r'[56]\s*직급|전기원|업무원|활선원|대치직군',
    'security_police':r'청원경찰|청경|특수경비','discipline_request':r'징계\s*양정\s*요구|양정\s*요구',
    'volunteer':r'봉사|사회공헌','safety_staff':r'안전관리자|보건관리자|안전.?보건.?전문인력|전문인력.{0,8}배치'}

def enabled():return os.getenv('KLINK_HR_REVIEW_EXPANSION')=='1'
def require_enabled():
    if not enabled() or not previous.enabled() or os.getenv('KLINK_SUPABASE_HOLD')!='1':raise ValueError('NATIVE_REVIEW_REQUIRES_HOLD')

def fingerprint():
    require_enabled()
    if previous.file_sha(DATA/'manifest.json')!=MANIFEST_SHA:raise ValueError('NATIVE_REVIEW_MANIFEST_CHANGED')
    manifest=previous.read(DATA/'manifest.json');paths=[DATA/'manifest.json']
    for name in manifest['package_files']:
        if Path(name).name!=name:raise ValueError('NATIVE_REVIEW_PACKAGE_PATH_INVALID')
        paths.append(DATA/name)
    for name in manifest['inputs']:
        path=(WORKSPACE/name).resolve()
        if not path.is_relative_to(WORKSPACE.resolve()):raise ValueError('NATIVE_REVIEW_INPUT_PATH_INVALID')
        paths.append(path)
    return previous.fingerprint()+tuple(previous.stamp(p) for p in paths)

@lru_cache(maxsize=1)
def load(stamps):
    from . import hr_live_data,hr_preflight
    require_enabled()
    if previous.file_sha(DATA/'manifest.json')!=MANIFEST_SHA:raise ValueError('NATIVE_REVIEW_MANIFEST_CHANGED')
    manifest=previous.read(DATA/'manifest.json');counts=manifest['counts'];prior=previous.package()
    if (manifest.get('schema')!='klink-hr-native-review-connection-v1' or manifest.get('profile')!=PROFILE
        or manifest.get('company')!='KEPCO' or manifest.get('prior_manifest_sha256')!=previous.MANIFEST_SHA
        or manifest.get('human_approved') is not False or manifest.get('ktcs_applicable') is not False
        or manifest.get('supabase_ingestion')!='HOLD' or counts.get('active_sources')!=705
        or counts.get('new_active_sources')!=105 or counts.get('remaining_inactive')!=151
        or counts.get('reviewed_hold_sources')!=256 or counts.get('new_document_embeddings')!=1):raise ValueError('NATIVE_REVIEW_SCOPE_INVALID')
    for name,expected in manifest['package_files'].items():
        if Path(name).name!=name or previous.file_sha(DATA/name)!=expected:raise ValueError('NATIVE_REVIEW_PACKAGE_CHANGED')
    for name,expected in manifest['inputs'].items():
        path=(WORKSPACE/name).resolve()
        if not path.is_relative_to(WORKSPACE.resolve()) or previous.file_sha(path)!=expected:raise ValueError('NATIVE_REVIEW_INPUT_CHANGED')
    active=previous.rows(DATA/'active-sources.jsonl');catalog=previous.rows(DATA/'connection-catalog.jsonl')
    allowed={r['id'] for r in active};new={r['id'] for r in previous.rows(DATA/'new-sources.jsonl')}
    held={r['id'] for r in catalog if r['status']=='review_only'};old={r['id'] for r in prior['active']}
    audit=previous.read(DATA/'review-audit.json');records={r['id']:r for r in audit['records']}
    if (len(active)!=len(allowed) or len(allowed)!=705 or not old<=allowed or allowed-old!=new or len(new)!=105
        or len(catalog)!=796 or len({r['id'] for r in catalog})!=796 or len(held)!=151 or allowed&held
        or set(records)!={r['id'] for r in prior['catalog'] if r['status']=='review_only'}
        or {sid for sid,r in records.items() if r['status']=='release'}!=new):raise ValueError('NATIVE_REVIEW_ID_SET_CHANGED')
    canonical=hr_live_data.canonical_sources(allowed)
    for row in active:
        source=canonical[row['id']]
        if (row['text']!=source['text'] or row['sha256']!=source['text_sha256']
            or hashlib.sha256(row['text'].encode()).hexdigest()!=row['sha256']
            or row['source_file_sha256']!=source['source_file_sha256'] or row['version']!=source['file_version_key']
            or row['company']!='KEPCO' or row['human_approved'] is not False or row['ktcs_applicable'] is not False
            or row['answer_eligible'] is not True or row['review_only'] is not False or hr_preflight.PRIVATE.search(row['text'])):
            raise ValueError('NATIVE_REVIEW_SOURCE_CHANGED')
        if row['id'] in new:
            record=records[row['id']]
            if (record['reasons'] or record['mapping_errors'] or not record['codex_source_content_review']
                or not record['native_checks'] or not all(c['passed'] for c in record['native_checks'])
                or record['text_sha256']!=row['sha256'] or record['source_file_sha256']!=row['source_file_sha256']
                or record['version']!=row['version'] or record['scope_guard']!=row.get('question_scope_guard')
                or row.get('question_scope_guard') not in GUARDS or row['section']!=source['heading_path']):raise ValueError('NATIVE_REVIEW_RELEASE_PROOF_INVALID')
        for span in row.get('source_spans',[]):
            if not 0<=span['start']<span['end']<=len(row['text']) or row['text'][span['start']:span['end']]!=span['text']:raise ValueError('NATIVE_REVIEW_SPAN_INVALID')
        row.update(source_scope='expanded',unified_source_scope=True,source_mapping_verified=True)
    review=previous.rows(DATA/'review-windows.jsonl')
    # Every review window must be an unchanged prior window, still held.
    prior_windows={r['window_id']:r for r in previous.rows(previous.DATA/'review-windows.jsonl')}
    for row in review:
        original=prior_windows.get(row['window_id'],{})
        if row['id'] not in held or any(row.get(k)!=original.get(k) for k in ['id','text','source_range','title','section']):raise ValueError('NATIVE_REVIEW_EXCERPT_CHANGED')
    return dict(active=active,catalog=catalog,counts=counts,new_ids=new,audit=audit)

def package():require_enabled();return load(fingerprint())
@lru_cache(maxsize=1)
def _corpus(stamps):
    from . import hr_live_data
    return hr_live_data.enrich_sources(load(stamps)['active'])
def corpus():require_enabled();return _corpus(fingerprint())

def scope_matches(question,row):
    if row.get('review_origin')!='hr_native_review_20261119':return previous.scope_matches(question,row)
    guard=row.get('question_scope_guard')
    if guard not in GUARDS:return False
    return GUARDS[guard] is None or bool(re.search(GUARDS[guard],question))

def supplemental_vectors(allowed):
    import numpy as np
    from . import hr_vectors
    package()
    metadata=previous.read(DATA/'supplemental-vector-metadata.json')
    windows=previous.rows(DATA/'supplemental-windows.jsonl');vectors=np.load(DATA/'supplemental-vectors.npy',allow_pickle=False)
    if (any(metadata.get(k)!=v for k,v in dict(model=hr_vectors.MODEL,revision=hr_vectors.REVISION,weights_sha256=hr_vectors.WEIGHTS,
        dimension=1024,normalized=True,truncation=False,source_only=True,question_or_answer_indexing=False).items())
        or metadata['ids']!=[w['id'] for w in windows] or metadata['vectors_sha256']!=previous.file_sha(DATA/'supplemental-vectors.npy')
        or metadata['windows_sha256']!=previous.file_sha(DATA/'supplemental-windows.jsonl')
        or vectors.shape!=(1,1024) or vectors.dtype!=np.float32 or not np.isfinite(vectors).all()
        or abs(float(np.linalg.norm(vectors[0]))-1)>1e-4):raise ValueError('NATIVE_REVIEW_VECTOR_INVALID')
    for w in windows:
        row=allowed.get(w['unit_record_id'])
        if (row is None or row['id']!='HF-6c59cff262bbf9907bc4b8be2b24' or w['retrieval_only'] is not True
            or w['source_file_sha256']!=row['source_file_sha256'] or w['start']!=0 or w['end']!=len(row['text'])
            or w['text_sha256']!=row['sha256'] or w['retrieval_text']!=row['title']+' > '+row['section']+'\n'+row['text']
            or hashlib.sha256(w['retrieval_text'].encode()).hexdigest()!=w['retrieval_text_sha256']):raise ValueError('NATIVE_REVIEW_VECTOR_SOURCE_INVALID')
    return [w['unit_record_id'] for w in windows],vectors

def review_search(question,category='hr_candidates',limit=5):
    from . import hr_evidence
    package()
    if not isinstance(question,str) or not 2<=len(question.strip())<=500 or hr_evidence.PRIVATE.search(question):raise ValueError('NATIVE_REVIEW_QUESTION_INVALID')
    if category=='non_hr':return []
    if category not in {'hr_candidates','hr','mixed','needs_review','all'}:raise ValueError('NATIVE_REVIEW_CATEGORY_INVALID')
    words=sorted(set(hr_evidence.tokens(question))-hr_evidence.STOPWORDS)
    if not words:return []
    expression=' OR '.join('"'+word.replace('"','""')+'"' for word in words);result=[];seen=set()
    with closing(sqlite3.connect((DATA/'review-search.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
        for body,rank in db.execute('SELECT record,bm25(excerpts) FROM excerpts WHERE excerpts MATCH ? ORDER BY bm25(excerpts),rowid LIMIT 200',(expression,)):
            row=json.loads(body)
            if row['id'] in seen or category=='hr' and row['domain_label']!='HR' or category=='mixed' and row['domain_label']!='MIXED':continue
            if hr_evidence.PRIVATE.search(row['text']):raise ValueError('NATIVE_REVIEW_PRIVATE')
            seen.add(row['id']);result.append(dict(**row,score=-rank,company='KEPCO',human_approved=False,ktcs_applicable=False,
                answer_eligible=False,review_only=True,source_mapping_verified=True,excerpt_only=True,
                domain_method='HR_HELD_NATIVE_REVIEW_20261119'))
            if len(result)>=max(1,min(limit,5)):break
    return result
