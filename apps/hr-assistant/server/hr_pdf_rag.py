"""Private PDF ingestion into the existing HR RAG, with immutable source mappings.

The KEPCO corpus is read-only. These uploads live in a separate local registry,
are owned by an authenticated account, and never become company-approved rules.
"""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import sqlite3
import threading
import time
import unicodedata
import uuid

from fastapi import HTTPException
import numpy as np

from operations.pdf_runtime import read_pdf, page_text, render_page_png
from . import hr_evidence, hr_identity, hr_vectors, hr_work_media

VERSION = 'hr-private-pdf-rag-20261124-v1'
MAX_BYTES = 5 * 1024 * 1024
MAX_PAGES = 20
MAX_TEXT = 200_000
MAX_WINDOWS = 600
ACTIVE_STATES = {'queued', 'extracting', 'chunking', 'embedding'}
STAGES = {'queued':'처리 대기', 'extracting':'본문·OCR 추출', 'chunking':'조문·페이지 청킹',
          'embedding':'임베딩·검색 색인', 'ready':'질문 가능', 'needs_review':'원문 확인 필요', 'error':'처리 실패'}
ARTICLE = re.compile(r'(?m)^[ \t]*(제\s*\d+\s*조(?:\s*의\s*\d+)?\s*\([^\n)]{1,90}\))')
APPENDIX = re.compile(r'(?m)^[ \t]*[<\[]?\s*(별\s*(?:표|지)\s*\d+[^\n]{0,90})')
SUPPLEMENT = re.compile(r'(?m)^[ \t]*(부\s*칙(?:\s*\([^\n)]{0,60}\))?)\s*$')
HEADING = re.compile(r'(?m)^[ \t]*(제\s*\d+\s*[장절]\s+[^\n]{1,90})')
DOC_ID = re.compile(r'[a-f0-9]{32}')
SOURCE_ID = re.compile(r'UP-([a-f0-9]{32})-(\d{4})')
POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix='hr-pdf-rag')
LOCK = threading.Lock()
ACTIVE: set[str] = set()


def digest(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode('utf-8')).hexdigest()


def root():
    return Path(os.getenv('KLINK_HR_PDF_DATA', str(Path(os.getenv('KLINK_DATA_DIR',
        Path(__file__).parent/'.data'))/'private-pdf-rag')))


@contextmanager
def connect():
    directory = root()
    directory.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(directory/'registry.sqlite3', timeout=15)
    db.row_factory = sqlite3.Row
    try:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS documents(
          id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, file_sha TEXT NOT NULL,
          status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '', pages INTEGER NOT NULL DEFAULT 0,
          source_count INTEGER NOT NULL DEFAULT 0, window_count INTEGER NOT NULL DEFAULT 0,
          completed INTEGER NOT NULL DEFAULT 0, manifest TEXT, manifest_sha TEXT,
          created REAL NOT NULL, updated REAL NOT NULL, UNIQUE(owner,file_sha));
        CREATE TABLE IF NOT EXISTS windows(
          document_id TEXT NOT NULL REFERENCES documents(id), ordinal INTEGER NOT NULL,
          source_id TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL, text_sha TEXT NOT NULL,
          embedding BLOB NOT NULL, embedding_sha TEXT NOT NULL,
          PRIMARY KEY(document_id,ordinal));
        CREATE INDEX IF NOT EXISTS owner_documents ON documents(owner,created);
        ''')
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def owner(session):
    if session.get('mode') == 'reference' and not session.get('_invalidated'):
        import secrets
        from .benefits_api import LOCK
        with LOCK:
            return session.setdefault('reference_document_owner','reference-pdf:'+secrets.token_hex(24))
    return hr_identity.principal(session)['id']


def path_for(document_id):
    if not DOC_ID.fullmatch(document_id):
        raise HTTPException(404, '본인 PDF를 찾지 못했어요.')
    return root()/'files'/(document_id+'.pdf')


def owned(db, account, document_id):
    row = db.execute('SELECT * FROM documents WHERE id=? AND owner=?',(document_id,account)).fetchone()
    if not row:
        raise HTTPException(404,'본인 PDF를 찾지 못했어요.')
    return row


def public(row):
    review_count=sum(s.get('review_only') is True for s in json.loads(row['manifest'])['sources']) if row['manifest'] else 0
    return dict(id=row['id'], name=row['name'], status=row['status'], stage=STAGES[row['status']],
        pages=row['pages'], source_count=row['source_count'], window_count=row['window_count'],
        completed=row['completed'], error=row['error'], access_scope='SELF',
        source_file_sha256=row['file_sha'], model=hr_vectors.MODEL, dimension=1024,
        review_count=review_count,pipeline_version=VERSION, created_at=row['created'], updated_at=row['updated'])


def listing(account):
    with connect() as db:
        return [public(row) for row in db.execute('SELECT * FROM documents WHERE owner=? ORDER BY created DESC LIMIT 100',(account,))]


def get(account, document_id):
    with connect() as db:
        row=owned(db,account,document_id)
        with LOCK:
            interrupted=row['status'] in ACTIVE_STATES and document_id not in ACTIVE
        if interrupted:
            db.execute("UPDATE documents SET status='error',error=?,updated=? WHERE id=?",
                ('처리 중 서버가 다시 시작됐어요. 다시 처리를 눌러 주세요.',time.time(),document_id))
            row=owned(db,account,document_id)
        return public(row)


def update(document_id, **values):
    values['updated']=time.time()
    with connect() as db:
        db.execute('UPDATE documents SET '+','.join(key+'=?' for key in values)+' WHERE id=?',
                   (*values.values(),document_id))


def enqueue(document_id):
    with LOCK:
        if document_id in ACTIVE:
            return
        if len(ACTIVE)>=4:
            raise HTTPException(429,'PDF 처리 작업이 진행 중이에요. 완료 후 다시 올려 주세요.')
        ACTIVE.add(document_id)
    POOL.submit(process_document,document_id)


def register(account, filename, data, *, schedule=True):
    name=PureWindowsPath(filename or '').name
    if (not name or len(name)>150 or any(ord(c)<32 for c in name)
            or not name.lower().endswith('.pdf') or not data.startswith(b'%PDF-')):
        raise HTTPException(422,'PDF 파일을 선택해 주세요.')
    if not data or len(data)>MAX_BYTES:
        raise HTTPException(413,'PDF는 5MB 이하로 올려 주세요.')
    name=hr_work_media.mask(name)
    if hr_evidence.PRIVATE.search(name):
        raise HTTPException(422,'파일 이름의 개인정보·인증정보를 지워 주세요.')
    sha=digest(data)
    with connect() as db:
        old=db.execute('SELECT * FROM documents WHERE owner=? AND file_sha=?',(account,sha)).fetchone()
        if old:
            return public(old)
        if db.execute('SELECT count(*) FROM documents WHERE owner=?',(account,)).fetchone()[0]>=100:
            raise HTTPException(422,'등록된 PDF 목록을 먼저 정리해 주세요.')
        document_id=uuid.uuid4().hex
        path=path_for(document_id)
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(data)
        now=time.time()
        db.execute('INSERT INTO documents(id,owner,name,file_sha,status,created,updated) VALUES(?,?,?,?,?,?,?)',
                   (document_id,account,name,sha,'queued',now,now))
    if schedule:
        try:
            enqueue(document_id)
        except HTTPException:
            update(document_id,status='error',error='처리 대기열이 가득 찼어요. 다시 처리해 주세요.')
            raise
    with connect() as db:
        return public(owned(db,account,document_id))


def retry(account,document_id):
    with connect() as db:
        row=owned(db,account,document_id)
        if row['status'] not in {'error','needs_review'}:
            raise HTTPException(409,'처리 실패·확인 필요 PDF만 다시 처리할 수 있어요.')
        db.execute("UPDATE documents SET status='queued',error='',completed=0,updated=? WHERE id=?",(time.time(),document_id))
    enqueue(document_id)
    return get(account,document_id)


def extract_pages(data):
    reader=read_pdf(data,max_pages=MAX_PAGES)
    pages=[]
    scanned=[]
    for index,page in enumerate(reader.pages,1):
        # The form reader preserves visual columns. RAG needs native reading
        # order: layout mode interleaves unrelated left/right newspaper columns.
        text=unicodedata.normalize('NFC',page.extract_text(extraction_mode='plain') or '').replace('\r\n','\n').replace('\r','\n')
        if len(re.sub(r'\s','',text))<5:
            scanned.append(index)
            if len(scanned)>4:
                raise ValueError('스캔 PDF는 한 번에 4쪽까지 읽어요. PDF를 나누어 올려 주세요.')
            text=hr_work_media.windows_ocr(render_page_png(data,index-1),'.png',layout=True)
        text=hr_work_media.mask(text)
        if not text.strip() or '\x00' in text or hr_evidence.PRIVATE.search(text):
            raise ValueError(f'{index}쪽의 본문·개인정보를 확인해야 해요. 읽기 가능한 비식별 PDF를 올려 주세요.')
        pages.append(dict(page=index,text=text,sha256=digest(text),ocr=index in scanned,
                          extraction='ocr_word_positions' if index in scanned else 'pdf_native_reading_order'))
    if sum(len(p['text']) for p in pages)>MAX_TEXT:
        raise ValueError('본문이 처리 범위를 넘었어요. 문서를 나누어 올려 주세요.')
    return pages


def build_sources(document_id,name,file_sha,pages):
    text='\n\n'.join(page['text'] for page in pages)
    title=Path(name).stem
    positions=[];cursor=0
    for page in pages:
        positions.append((page['page'],cursor,cursor+len(page['text'])))
        cursor+=len(page['text'])+2
    if not hr_evidence.is_hr_question(title+'\n'+text):
        raise ValueError('인사·근태 관련 본문을 확인하지 못했어요. 인사 규정 PDF를 올려 주세요.')
    articles=list(ARTICLE.finditer(text));appendices=sorted([*APPENDIX.finditer(text),*SUPPLEMENT.finditer(text)],key=lambda m:m.start())
    boundaries=sorted({0,*(m.start() for m in articles),*(m.start() for m in appendices),len(text)})
    if not articles and not appendices:
        boundaries=[0]+[b+2 for _,_,b in positions[:-1]]+[len(text)]
    else:
        # Keep article continuations intact, but do not join all appendix tables
        # to the final article. Table pages retain provenance and stay on hold.
        for match in appendices:
            end=next(b for b in boundaries if b>match.start())
            boundaries.extend(a for _,a,_ in positions if match.start()<a<end)
        boundaries=sorted(set(boundaries))
    headings=list(HEADING.finditer(text))
    sources=[]
    for start,end in zip(boundaries,boundaries[1:]):
        body=text[start:end]
        leading=len(body)-len(body.lstrip())
        start+=leading;body=body.strip();end=start+len(body)
        if len(body)<8:
            continue
        appendix=APPENDIX.match(body)
        preceding_appendix=next((m for m in reversed(appendices) if m.start()<=start),None)
        # Repeated article numbers inside appendices/amendment history must not
        # be mistaken for the primary employee rule with the same article number.
        on_hold=preceding_appendix is not None
        if len(body)>10_000:
            raise ValueError('긴 조문에서 조건·예외를 안전하게 분리할 수 없어요. 조문 단위 PDF로 나누어 올려 주세요.')
        article=ARTICLE.match(body)
        context=[]
        for match in headings:
            if match.start()>=start:break
            label=match[1].strip()
            if re.match(r'제\s*\d+\s*장',label):context=[label]
            else:context=[h for h in context if re.match(r'제\s*\d+\s*장',h)]+[label]
        heading=(article[1].strip() if article else appendix[1].strip() if appendix else
                 f'{next(p for p,a,b in positions if a<=start<b)}쪽 본문')
        page_spans=[dict(page=p,start=max(0,a-start),end=min(end,b)-start)
                    for p,a,b in positions if max(start,a)<min(end,b)]
        if not page_spans:
            raise ValueError('본문과 원문 페이지 연결을 확인하지 못했어요.')
        # A non-HR appendix remains preserved in the PDF, outside the answer index.
        if not hr_evidence.is_hr_question(title+' '.join(context)+' '+heading+' '+body):
            continue
        sid=f'UP-{document_id}-{len(sources):04d}'
        sources.append(dict(id=sid,title=title,section=' > '.join([title,*context,heading]),text=body,
            sha256=digest(body),source_file_sha256=file_sha,version='uploaded:'+file_sha,
            company='USER_UPLOAD',employee_scope='로그인한 본인의 업로드 자료',
            review_status='STRUCTURE_REVIEW_REQUIRED' if on_hold else 'AUTOMATED_UPLOAD_PROVENANCE_NOT_HUMAN_APPROVED',human_approved=False,
            effective_status='UNVERIFIED',ktcs_applicable=False,answer_eligible=not on_hold,review_only=on_hold,
            source_mapping_verified=True,source_role='uploaded_table_or_form' if on_hold else 'uploaded_reference',
            source_context='사용자가 업로드한 PDF의 설명용 자료입니다. 회사의 적용 승인·현행성은 확인되지 않았습니다.',
            access_scope='SELF',uploaded_document_id=document_id,page_start=page_spans[0]['page'],
            page_end=page_spans[-1]['page'],page_spans=page_spans,document_start=start,document_end=end,
            original_url=f'/api/benefits/hr/documents/{document_id}/original#page={page_spans[0]["page"]}'))
    if not sources:
        raise ValueError('답변에 연결할 수 있는 인사 본문을 확인하지 못했어요.')
    return sources,text


def windows_for(sources):
    windows=[]
    for source in sources:
        if source['review_only']:
            continue
        prefix=source['section'][-65:]+'\n'
        size=450-len(prefix)
        start=0
        while start<len(source['text']):
            end=min(len(source['text']),start+size)
            if end<len(source['text']):
                split=source['text'].rfind('\n',start+size//2,end)
                if split>start:end=split+1
            part=source['text'][start:end]
            windows.append(dict(source_id=source['id'],start=start,end=end,text_sha=digest(part),input=prefix+part))
            if end==len(source['text']):break
            start=max(start+1,end-65)
    if len(windows)>MAX_WINDOWS:
        raise ValueError('검색 조각이 처리 범위를 넘었어요. 문서를 나누어 올려 주세요.')
    return windows


def embed(text):
    state=hr_vectors.request('/health')
    if (state.get('ready') is not True or state.get('numeric_reference_state')!='PASSED'
            or state.get('parameter_readback_passed') is not True or state.get('resident_encoder_layer_count')!=24):
        raise ValueError('임베딩 모델의 검증 상태를 확인하지 못했어요.')
    value=hr_vectors.request('/embed',dict(text=text))
    vector=np.asarray(value.get('vector'),dtype=np.float32)
    if vector.shape!=(1024,) or not np.isfinite(vector).all() or abs(float(np.linalg.norm(vector))-1)>1e-4:
        raise ValueError('임베딩 벡터 형식을 확인하지 못했어요.')
    return vector


def process_document(document_id):
    try:
        with connect() as db:
            row=db.execute('SELECT * FROM documents WHERE id=?',(document_id,)).fetchone()
            if not row or row['status'] not in ACTIVE_STATES:return
        data=path_for(document_id).read_bytes()
        if digest(data)!=row['file_sha']:raise ValueError('업로드 원본 해시가 달라졌어요. 다시 올려 주세요.')
        update(document_id,status='extracting',completed=0,error='')
        pages=extract_pages(data)
        update(document_id,status='chunking',pages=len(pages))
        sources,text=build_sources(document_id,row['name'],row['file_sha'],pages)
        windows=windows_for(sources)
        if not windows:
            raise ValueError('표·서식 구조를 먼저 확인해야 해요. 답변 가능한 인사 조문을 연결하지 못했어요.')
        update(document_id,status='embedding',source_count=sum(s['answer_eligible'] for s in sources),window_count=len(windows))
        vectors=[];cache={}
        for index,window in enumerate(windows,1):
            key=digest(window['input'])
            if key not in cache:cache[key]=embed(window['input'])
            vectors.append(cache[key].tobytes())
            update(document_id,completed=index)
        manifest=dict(version=VERSION,file_sha256=row['file_sha'],pages=pages,text_sha256=digest(text),sources=sources,
            encoder=dict(model=hr_vectors.MODEL,revision=hr_vectors.REVISION,weights_sha256=hr_vectors.WEIGHTS,
                         dimension=1024,normalized=True,truncation=False),
            windows=[{k:v for k,v in w.items() if k!='input'} for w in windows])
        body=json.dumps(manifest,ensure_ascii=False,sort_keys=True)
        if digest(path_for(document_id).read_bytes())!=row['file_sha']:
            raise ValueError('처리 중 원본이 바뀌었어요. 다시 올려 주세요.')
        with connect() as db:
            db.execute('DELETE FROM windows WHERE document_id=?',(document_id,))
            db.executemany('INSERT INTO windows VALUES(?,?,?,?,?,?,?,?)',[
                (document_id,i,w['source_id'],w['start'],w['end'],w['text_sha'],vector,digest(vector))
                for i,(w,vector) in enumerate(zip(windows,vectors,strict=True))])
            db.execute("UPDATE documents SET status='ready',manifest=?,manifest_sha=?,updated=? WHERE id=?",
                       (body,digest(body),time.time(),document_id))
    except (ValueError,HTTPException) as error:
        message=str(error.detail) if isinstance(error,HTTPException) else str(error)
        update(document_id,status='needs_review',error=message[:220])
    except Exception:
        update(document_id,status='error',error='PDF 처리를 완료하지 못했어요. 원문과 검색 모델 연결을 확인한 뒤 다시 처리해 주세요.')
    finally:
        with LOCK:ACTIVE.discard(document_id)


def snapshot(account,document_id):
    with connect() as db:
        row=owned(db,account,document_id)
        if row['status']!='ready':raise HTTPException(409,'PDF가 질문 가능한 상태인지 확인해 주세요.')
        if not row['manifest'] or digest(row['manifest'])!=row['manifest_sha']:
            raise ValueError('PDF 원문 목록 해시가 달라졌어요.')
        manifest=json.loads(row['manifest'])
        if (manifest['file_sha256']!=row['file_sha'] or digest(path_for(document_id).read_bytes())!=row['file_sha']
            or manifest['encoder']!=dict(model=hr_vectors.MODEL,revision=hr_vectors.REVISION,
                weights_sha256=hr_vectors.WEIGHTS,dimension=1024,normalized=True,truncation=False)):
            raise ValueError('PDF 원문·임베딩 버전이 달라졌어요.')
        text='\n\n'.join(p['text'] for p in manifest['pages'])
        if digest(text)!=manifest['text_sha256'] or any(digest(p['text'])!=p['sha256'] for p in manifest['pages']):
            raise ValueError('PDF 본문의 페이지 해시가 달라졌어요.')
        for source in manifest['sources']:
            if (source['uploaded_document_id']!=document_id or source['source_file_sha256']!=row['file_sha']
                or text[source['document_start']:source['document_end']]!=source['text']
                or digest(source['text'])!=source['sha256']):
                raise ValueError('청크와 PDF 원문 위치가 일치하지 않아요.')
        stored=db.execute('SELECT * FROM windows WHERE document_id=? ORDER BY ordinal',(document_id,)).fetchall()
        if len(stored)!=len(manifest['windows']):raise ValueError('검색 조각 수가 달라졌어요.')
        vectors=[]
        allowed={s['id']:s for s in manifest['sources']}
        for item,meta in zip(stored,manifest['windows'],strict=True):
            if ({k:item[k] for k in ('source_id','start','end','text_sha')}!=meta
                or item['source_id'] not in allowed
                or digest(allowed[item['source_id']]['text'][item['start']:item['end']])!=item['text_sha']
                or digest(item['embedding'])!=item['embedding_sha']):
                raise ValueError('검색 조각·벡터의 원문 연결이 달라졌어요.')
            vector=np.frombuffer(item['embedding'],dtype=np.float32)
            if vector.shape!=(1024,) or not np.isfinite(vector).all() or abs(float(np.linalg.norm(vector))-1)>1e-4:
                raise ValueError('검색 벡터를 확인하지 못했어요.')
            vectors.append(vector)
        return deepcopy(manifest['sources']),manifest['windows'],np.asarray(vectors),row['manifest_sha']


def self_reference_ids(source,rows):
    """Resolve bare article references, never a parent law/regulation by number."""
    result=[]
    for match in re.finditer(r'제\s*\d+\s*조(?:\s*의\s*\d+)?',source['text']):
        prefix=source['text'][max(0,match.start()-24):match.start()]
        if (re.search(r'(?:규정|세칙|지침|법|령|법률|규칙|[」』])\s*$',prefix)
                and not re.search(r'이\s*(?:규정|세칙|지침|규칙)\s*$',prefix)):
            continue
        for target in rows:
            if (target['answer_eligible'] and target['uploaded_document_id']==source['uploaded_document_id']
                and hr_evidence.article_key(target['section'].split(' > ')[-1])==hr_evidence.article_key(match[0])):
                result.append(target['id'])
    return list(dict.fromkeys(result))


class Evidence:
    company='USER_UPLOAD'

    def __init__(self,account,document_ids):
        if not 1<=len(document_ids)<=3 or len(set(document_ids))!=len(document_ids):
            raise HTTPException(422,'본인 PDF를 1~3개 선택해 주세요.')
        self.account=account;self.document_ids=document_ids
        self.rows=[];self.windows=[];vectors=[];self.stamps=[]
        for document_id in document_ids:
            rows,windows,matrix,stamp=snapshot(account,document_id)
            self.rows.extend(s for s in rows if s['answer_eligible']);self.windows.extend(windows);vectors.extend(matrix);self.stamps.append(stamp)
        self.vectors=np.asarray(vectors,dtype=np.float32)
        self.allowed={s['id']:s for s in self.rows}

    def summary(self):
        return dict(method='uploaded_bge_m3_hybrid',company=self.company,access_scope='SELF',
            source_count=len(self.rows),document_count=len(self.document_ids),document_ids=self.document_ids,
            source_scope='uploaded',review_only_count=0,ktcs_applicable=False,human_approved_count=0,
            model=hr_vectors.MODEL,dimension=1024,pipeline_version=VERSION)

    def search(self,question,semantic_plan=None):
        queries=semantic_plan.queries(question)[:3] if semantic_plan else [question]
        counts=[Counter(hr_evidence.tokens(s['section']+' '+s['text'])) for s in self.rows]
        lengths=[sum(c.values()) for c in counts];average=sum(lengths)/max(1,len(lengths))
        scores={s['id']:0. for s in self.rows}
        for query in dict.fromkeys(queries):
            lexical={s['id']:0. for s in self.rows}
            terms=set(hr_evidence.tokens(query))-hr_evidence.STOPWORDS
            for term in terms:
                frequency=sum(term in count for count in counts)
                idf=math.log(1+(len(counts)-frequency+.5)/(frequency+.5))
                for s,count,length in zip(self.rows,counts,lengths,strict=True):
                    tf=count[term]
                    lexical[s['id']]+=idf*tf*2.5/(tf+1.5*(.25+.75*length/max(1,average)))
            vector=embed(query)
            dense={s['id']:-1. for s in self.rows}
            for window,value in zip(self.windows,self.vectors@vector,strict=True):
                dense[window['source_id']]=max(dense[window['source_id']],float(value))
            lexical_ids=sorted(lexical,key=lambda sid:(-lexical[sid],sid))
            fused=hr_vectors.fuse([sid for sid in lexical_ids if lexical[sid]>0],dense)
            for sid,score in fused.items():scores[sid]+=score
        ordered=sorted(scores,key=lambda sid:(-scores[sid],sid))
        # Explicit article references resolve only inside this uploaded document.
        selected=ordered[:4]
        for sid in list(selected):
            for target in self_reference_ids(self.allowed[sid],self.rows):
                if target not in selected:selected.append(target)
        return [{**self.allowed[sid],'score':round(scores[sid],8)} for sid in selected[:5]]

    def verify(self,question,selected):
        if not 1<=len(selected)<=5:raise ValueError('허용된 출처 수를 확인하지 못했어요.')
        current=[];stamps=[]
        for document_id in self.document_ids:
            try:rows,_,_,stamp=snapshot(self.account,document_id)
            except HTTPException as error:raise ValueError('PDF 접근 범위를 다시 확인해야 해요.') from error
            current.extend(s for s in rows if s['answer_eligible']);stamps.append(stamp)
        if stamps!=self.stamps:raise ValueError('처리 중 PDF 버전이 바뀌었어요.')
        allowed={s['id']:s for s in current};seen=set();verified=[]
        for candidate in selected:
            sid=candidate.get('id')
            if sid in seen or sid not in allowed or {k:v for k,v in candidate.items() if k!='score'}!=allowed[sid]:
                raise ValueError('허용된 업로드 출처와 일치하지 않아요.')
            seen.add(sid);verified.append(deepcopy(candidate))
        return verified


def source(account,source_id):
    match=SOURCE_ID.fullmatch(source_id)
    if not match:raise HTTPException(404,'업로드 출처를 찾지 못했어요.')
    rows,_,_,_=snapshot(account,match[1])
    row=next((s for s in rows if s['id']==source_id),None)
    if row is None:raise HTTPException(404,'업로드 출처를 찾지 못했어요.')
    return row
