"""Versioned HR-domain connection. Review excerpts never enter generation."""
from contextlib import closing
from functools import lru_cache
from pathlib import Path
import hashlib,json,os,re,sqlite3

from .hr_paths import WORKSPACE, original_source_path
OUT=WORKSPACE/'outputs/klink_hr_domain_connection_20261119'
DATA=OUT/'data'
PROFILE='integrated-hr-domain-20261119-v1'
MANIFEST_SHA='8acf2824660c423efa005ef737f53ca0254728a622a8c8d4793d17c17d623507'
SAFE_FLAGS={'PARENT_JOIN_WHITESPACE_NOT_SOURCE_MAPPED','NO_CHAPTER_STRUCTURE_IN_SOURCE',
            'ARTICLE_NUMBER_RESTART_REVIEW','CIRCLED_PARAGRAPH_SEQUENCE_REVIEW'}

def enabled():return os.getenv('KLINK_HR_DOMAIN_CONNECTION')=='1'
def file_sha(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1048576),b''):h.update(block)
    return h.hexdigest()
def read(path):return json.loads(path.read_text(encoding='utf-8'))
def rows(path):return [json.loads(s) for s in path.read_text(encoding='utf-8').splitlines() if s]
def stamp(path):
    s=path.stat();return str(path),s.st_mtime_ns,s.st_size

@lru_cache(maxsize=2)
def originals(proof_stamp,metadata_stamp):
    from . import hr_source_scope
    proofs=read(DATA/'source-proofs.json')['documents']
    documents={r['unit_id']:r for r in rows(hr_source_scope.INPUTS['normalized_documents'])}
    result=[]
    for uid,proof in proofs.items():
        doc=documents[uid]
        if doc['unit_file_sha256']!=proof['original_sha256'] or doc['normalized_text_sha256']!=proof['normalized_sha256']:
            raise ValueError('DOMAIN_ORIGINAL_METADATA_CHANGED')
        result.extend([(original_source_path(doc['original_local_path'],proof['original_sha256']),proof['original_sha256']),
            (hr_source_scope.NORMALIZED/f'{uid}.txt',proof['normalized_sha256'])])
    return tuple(result)

def fingerprint():
    from . import hr_source_scope
    if file_sha(DATA/'manifest.json')!=MANIFEST_SHA:raise ValueError('DOMAIN_MANIFEST_CHANGED')
    manifest=read(DATA/'manifest.json')
    paths=[DATA/'manifest.json',hr_source_scope.INPUTS['normalized_documents']]
    for name in manifest['package_files']:
        if Path(name).name!=name:raise ValueError('DOMAIN_PACKAGE_PATH_INVALID')
        paths.append(DATA/name)
    for name in manifest['inputs']:
        path=(WORKSPACE/name).resolve()
        if not path.is_relative_to(WORKSPACE.resolve()):raise ValueError('DOMAIN_INPUT_PATH_INVALID')
        paths.append(path)
    paths.extend(path for path,_ in originals(stamp(DATA/'source-proofs.json'),stamp(hr_source_scope.INPUTS['normalized_documents'])))
    return tuple(stamp(path) for path in paths)

@lru_cache(maxsize=1)
def load(stamps):
    from . import hr_evidence,hr_live_data,hr_source_scope
    if not enabled() or os.getenv('KLINK_SUPABASE_HOLD')!='1':raise ValueError('DOMAIN_CONNECTION_REQUIRES_HOLD')
    if file_sha(DATA/'manifest.json')!=MANIFEST_SHA:raise ValueError('DOMAIN_MANIFEST_CHANGED')
    manifest=read(DATA/'manifest.json');counts=manifest['counts']
    if (manifest.get('schema')!='klink-hr-domain-connection-v1' or manifest.get('profile')!=PROFILE
            or manifest.get('company')!='KEPCO' or manifest.get('human_approved') is not False
            or manifest.get('ktcs_applicable') is not False or manifest.get('supabase_ingestion')!='HOLD'
            or counts.get('domain_chunks')!=796 or counts.get('active_sources')!=600
            or counts.get('new_active_sources')!=39 or counts.get('remaining_inactive')!=256
            or manifest.get('baseline_manifest_sha256')!=hr_live_data.MANIFEST_SHA
            or manifest.get('baseline_active_sha256')!=hr_live_data.ACTIVE_SHA):
        raise ValueError('DOMAIN_SCOPE_INVALID')
    for name,expected in manifest['package_files'].items():
        if Path(name).name!=name or file_sha(DATA/name)!=expected:raise ValueError('DOMAIN_PACKAGE_CHANGED')
    for name,expected in manifest['inputs'].items():
        path=(WORKSPACE/name).resolve()
        if not path.is_relative_to(WORKSPACE.resolve()) or file_sha(path)!=expected:raise ValueError('DOMAIN_INPUT_CHANGED')
    audit=read(hr_source_scope.MANIFEST)
    if file_sha(hr_source_scope.INPUTS['normalized_documents'])!=audit['inputs']['normalized_documents']:
        raise ValueError('DOMAIN_ORIGINAL_INDEX_CHANGED')
    for path,expected in originals(stamp(DATA/'source-proofs.json'),stamp(hr_source_scope.INPUTS['normalized_documents'])):
        if file_sha(path)!=expected:raise ValueError('DOMAIN_ORIGINAL_CHANGED')
    active=rows(DATA/'active-sources.jsonl');catalog=rows(DATA/'connection-catalog.jsonl')
    allowed={r['id'] for r in active};domain_ids={r['id'] for r in catalog}
    old={r['id'] for r in rows(hr_live_data.DATA/'active-sources.jsonl')}
    new={r['id'] for r in rows(DATA/'new-sources.jsonl')}
    held={r['id'] for r in catalog if r['status']=='review_only'}
    if len(active)!=len(allowed) or len(allowed)!=600 or len(catalog)!=len(domain_ids) or len(domain_ids)!=796 or not old<=allowed or allowed-old!=new or len(new)!=39 or len(held)!=256 or allowed&held:
        raise ValueError('DOMAIN_ID_SET_CHANGED')
    original=hr_live_data.canonical_sources(allowed|domain_ids)
    if set(original)!=allowed|domain_ids:raise ValueError('DOMAIN_CANONICAL_ID_MISSING')
    for row in catalog:
        source=original[row['id']]
        if any(row.get(a)!=source.get(b) for a,b in [('text_sha256','text_sha256'),('source_file_sha256','source_file_sha256'),('version','file_version_key')]):
            raise ValueError('DOMAIN_CATALOG_IDENTITY_CHANGED')
    for row in active:
        source=original[row['id']]
        if (row.get('text')!=source['text'] or row.get('sha256')!=source['text_sha256']
                or hashlib.sha256(row['text'].encode()).hexdigest()!=row['sha256']
                or row.get('version')!=source['file_version_key'] or row.get('source_file_sha256')!=source['source_file_sha256']
                or row.get('company')!='KEPCO' or row.get('human_approved') is not False
                or row.get('ktcs_applicable') is not False or row.get('answer_eligible') is not True
                or row.get('review_only') is not False or row.get('source_scope_reviewed') is not True
                or hr_evidence.PRIVATE.search(row['text'])):raise ValueError('DOMAIN_SOURCE_INVALID')
        if row['id'] in new:
            markers=[ord(m[1])-0x245f for m in re.finditer(r'(?m)^\s*([①-⑳])',row['text'])]
            if (source.get('answer_eligible') is not True or source.get('decision')!='HR'
                    or source.get('kind')!='ARTICLE' or source.get('needs_layout_review')
                    or set(source.get('quality_flags',[]))-SAFE_FLAGS
                    or (markers and markers!=list(range(1,len(markers)+1)))
                    or row['section']!=source['heading_path']):raise ValueError('DOMAIN_NEW_SOURCE_GATE_INVALID')
        for span in row.get('source_spans',[]):
            if not 0<=span['start']<span['end']<=len(row['text']) or row['text'][span['start']:span['end']]!=span['text']:
                raise ValueError('DOMAIN_SOURCE_SPAN_INVALID')
        row.update(source_scope='expanded',unified_source_scope=True,source_mapping_verified=True)
    review=rows(DATA/'review-windows.jsonl')
    if any(r['id'] not in held or original[r['id']]['text'][r['source_range'][0]:r['source_range'][1]]!=r['text'] for r in review):
        raise ValueError('DOMAIN_REVIEW_WINDOW_INVALID')
    return dict(active=active,catalog=catalog,counts=counts,new_ids=new)

def package():
    if not enabled() or os.getenv('KLINK_SUPABASE_HOLD')!='1':raise ValueError('DOMAIN_CONNECTION_REQUIRES_HOLD')
    return load(fingerprint())
@lru_cache(maxsize=1)
def _corpus(stamps):
    from . import hr_live_data
    return hr_live_data.enrich_sources(load(stamps)['active'])
def corpus():return _corpus(fingerprint())
def scope_matches(question,row):
    if row.get('review_origin')!='hr_domain_connection_20261119':return True
    if row['title']=='상임임원 복무규정_260930' or '> 제2장 임원연봉' in row['section']:
        return bool(re.search(r'임원|사장|상임감사위원|상임이사',question))
    if row['title']=='5직급관리규정':return bool(re.search(r'5\s*직급|6\s*직급|전기원|업무원|활선원|대치직군',question))
    if row['title']=='비정규직관리규정_260706':return bool(re.search(r'비정규|계약직|기간제|일용|단시간',question))
    return True

def review_search(question,category='hr_candidates',limit=5):
    from . import hr_evidence
    package()
    if not isinstance(question,str) or not 2<=len(question.strip())<=500 or hr_evidence.PRIVATE.search(question):
        raise ValueError('DOMAIN_REVIEW_QUESTION_INVALID')
    if category=='non_hr':return []
    if category not in {'hr_candidates','hr','mixed','needs_review','all'}:raise ValueError('DOMAIN_REVIEW_CATEGORY_INVALID')
    words=sorted(set(hr_evidence.tokens(question))-hr_evidence.STOPWORDS)
    if not words:return []
    expression=' OR '.join('"'+word.replace('"','""')+'"' for word in words)
    result=[];seen=set()
    with closing(sqlite3.connect((DATA/'review-search.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
        for body,rank in db.execute('SELECT record,bm25(excerpts) FROM excerpts WHERE excerpts MATCH ? ORDER BY bm25(excerpts),rowid LIMIT 200',(expression,)):
            row=json.loads(body)
            if row['id'] in seen or category=='hr' and row['domain_label']!='HR' or category=='mixed' and row['domain_label']!='MIXED':continue
            if hr_evidence.PRIVATE.search(row['text']):raise ValueError('DOMAIN_REVIEW_PRIVATE')
            seen.add(row['id'])
            result.append(dict(**row,score=-rank,company='KEPCO',human_approved=False,ktcs_applicable=False,
                answer_eligible=False,review_only=True,source_mapping_verified=True,excerpt_only=True,
                domain_method='EXISTING_HR_DOMAIN_EXPORT_SOURCE_ID_VERIFIED'))
            if len(result)>=max(1,min(limit,5)):break
    return result
