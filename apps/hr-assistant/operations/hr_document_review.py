"""Bounded local document extraction and source-bound contract prechecks.

Checks only whether labelled content can be identified, never legal validity,
signatures, authenticity, or an organization's final approval. No LLM or upload
content is sent to an external service.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import unicodedata
import zipfile
from pathlib import PureWindowsPath
from xml.etree import ElementTree as ET

MAX_FILE = 5 * 1024 * 1024
MAX_TEXT = 60_000
MAX_PAGES = 20
SOURCE_ID = 'HF-2e277cf7810444a260f3804742f9'
SOURCE_SHA = '03af69a782fd253436848388235c1ebc307860561f3a669bc6b4a148f7377c0a'
VERSION = 'kepco-contract-precheck-20261116-v1'
SCOPES = {'non_regular': '비정규직', 'part_time': '단시간 비정규직', 'unknown': '적용 대상 미확인'}
FIELD_SPECS = [
    ('period', '계약기간', ['계약기간', '근로계약기간'], '1. 계약기간에 관한 사항'),
    ('hours', '근로시간', ['소정근로시간', '근로시간'], '2. 근로시간․휴게에 관한 사항'),
    ('break', '휴게시간', ['휴게시간', '휴게'], '2. 근로시간․휴게에 관한 사항'),
    ('wage_parts', '임금 구성항목', ['임금구성항목', '임금구성', '급여구성', '급여항목'], '3. 임금의 구성항목․계산항목 및 지불방법에 관한 사항'),
    ('wage_calculation', '임금 계산항목', ['임금계산항목', '임금계산방법', '임금계산', '급여계산'], '3. 임금의 구성항목․계산항목 및 지불방법에 관한 사항'),
    ('payment', '임금 지급방법', ['임금지급방법', '지급방법', '지불방법'], '3. 임금의 구성항목․계산항목 및 지불방법에 관한 사항'),
    ('holiday', '휴일', ['휴일', '주휴일'], '4. 휴일․휴가에 관한 사항'),
    ('leave', '휴가', ['휴가', '연차유급휴가', '연차휴가'], '4. 휴일․휴가에 관한 사항'),
    ('place', '취업 장소', ['취업장소', '근무장소', '근무지'], '5. 취업 장소와 종사하여야 할 업무에 관한 사항'),
    ('duties', '담당 업무', ['담당업무', '업무내용', '종사업무', '직무내용'], '5. 취업 장소와 종사하여야 할 업무에 관한 사항'),
    ('days', '근로일', ['근로일', '근무일'], '6. 근로일 및 근로일별 근로시간(단시간 근로자에 한함)'),
    ('daily_hours', '근로일별 근로시간', ['근로일별근로시간', '요일별근로시간', '근무일별근로시간'], '6. 근로일 및 근로일별 근로시간(단시간 근로자에 한함)'),
]
EMPTY = re.compile(r'^(?:[\s_\-·.□○]*|미기재|미작성|미정|추후|확인\s*필요|TBD|N/?A)$', re.I)
SENSITIVE = re.compile(r'\b\d{6}[- ]?[1-4]\d{6}\b|sk-[A-Za-z0-9_-]{16,}|(?:api[_ -]?key|access[_ -]?token|password)\s*[:=]', re.I)


class ReviewInputError(ValueError):
    pass


def reference():
    from server.hr_live_data import verified_active_sources
    row = next((r for r in verified_active_sources() if r['id'] == SOURCE_ID), None)
    if not row or row.get('sha256') != SOURCE_SHA or hashlib.sha256(row['text'].encode()).hexdigest() != SOURCE_SHA:
        raise ReviewInputError('검토 기준 원문의 버전·허용 상태를 확인할 수 없습니다. 관리자에게 확인해 주세요.')
    if row.get('company') != 'KEPCO' or not row.get('answer_eligible') or row.get('review_only'):
        raise ReviewInputError('현재 자료는 사전검토 기준으로 사용할 수 없습니다.')
    for _, _, _, quote in FIELD_SPECS:
        if quote not in row['text']:
            raise ReviewInputError('기재항목과 원문 위치가 달라 검토를 중단했습니다.')
    return dict(id=row['id'], title=row['title'], section=row['section'], version=row['version'],
                sha256=SOURCE_SHA, text=row['text'], company='KEPCO', human_approved=False,
                ktcs_applicable=False, review_version=VERSION)


def policy():
    ref = reference()
    digest = hashlib.sha256(json.dumps([VERSION, SOURCE_ID, SOURCE_SHA, FIELD_SPECS], ensure_ascii=False).encode()).hexdigest()
    return dict(version=VERSION, sha256=digest, reference=ref, scopes=SCOPES,
                formats=['pdf', 'docx', 'txt', 'json'], max_file_bytes=MAX_FILE, max_pages=MAX_PAGES,
                review_kind='labelled_content_precheck', llm_calls=0, external_upload=False,
                checks=[dict(id=id, label=label, quote=quote, part_time_only=i>=10)
                        for i, (id, label, _, quote) in enumerate(FIELD_SPECS)],
                boundaries=['기재내용을 식별하는 사전검토이며 계약의 적법성·서명·진위는 담당자 확인이 필요합니다.',
                            '한전 비정규직 참고 기준입니다. KTcs 적용 승인이나 회사의 공식 접수·결재가 아닙니다.'])


def docx_form_lines(node, namespace):
    if node.tag == namespace+'p':
        yield ''.join(part.text or '' for part in node.iter(namespace+'t'))
    elif node.tag == namespace+'tbl':
        for row in node.findall(namespace+'tr'):
            cells = [
                ' '.join(''.join(part.text or '' for part in p.iter(namespace+'t')) for p in cell.iter(namespace+'p')).strip()
                for cell in row.findall(namespace+'tc')
            ]
            yield '\t'.join(cells)
        yield ''
    else:
        for child in node:
            yield from docx_form_lines(child, namespace)


def extract(filename: str, data: bytes, *, scrub=None, form_layout=False):
    name = PureWindowsPath(filename.replace('/', '\\')).name
    if not name or len(name) > 150 or any(ord(c) < 32 for c in name):
        raise ReviewInputError('파일 이름을 확인해 주세요.')
    if not data or len(data) > MAX_FILE:
        raise ReviewInputError('빈 파일은 등록할 수 없습니다. 파일은 5MB 이하로 올려 주세요.')
    ext = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
    unreadable = []
    pages = 1
    try:
        if ext == 'pdf':
            from .pdf_runtime import read_pdf, page_text
            try:
                doc = read_pdf(data, max_pages=MAX_PAGES)
            except ValueError as error:
                raise ReviewInputError(str(error)) from None
            pages = len(doc.pages)
            parts = []
            for i, page in enumerate(doc.pages):
                value = page_text(page)
                if len(re.sub(r'\s', '', value)) < 5:
                    unreadable.append(i+1)
                parts.append(value)
            text = '\n\n'.join(parts)
        elif ext == 'docx':
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                infos = archive.infolist()
                if len(infos)>500 or sum(i.file_size for i in infos)>15*1024*1024:
                    raise ReviewInputError('압축을 푼 문서 크기가 한도를 넘었습니다.')
                if sum(i.filename=='word/document.xml' for i in infos)!=1 or any(i.flag_bits&1 or 'vbaproject' in i.filename.lower() for i in infos):
                    raise ReviewInputError('일반 DOCX 문서만 지원합니다.')
                raw = archive.read('word/document.xml')
                if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
                    raise ReviewInputError('지원하지 않는 문서 구조입니다.')
                doc = ET.fromstring(raw)
                ns = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
                if form_layout:
                    lines = list(docx_form_lines(doc, ns))
                else:
                    lines = [''.join(t.text or '' for t in node.iter(ns+'t')) for node in doc.iter(ns+'p')]
                    # Contract prechecks use explicit label:value lines.
                    for row in doc.iter(ns+'tr'):
                        cells = [' '.join(t.text or '' for t in cell.iter(ns+'t')).strip() for cell in row.findall(ns+'tc')]
                        if len(cells)==2:
                            lines.append(cells[0].rstrip(':：')+': '+cells[1])
                text = '\n'.join(lines)
        elif ext in {'txt', 'json'}:
            text = data.decode('utf-8-sig', errors='strict')
            if ext=='json':
                value=json.loads(text)
                if not isinstance(value, dict) or len(value)>60 or any(not isinstance(k,str) or not isinstance(v,(str,int,float)) or isinstance(v,bool) for k,v in value.items()):
                    raise ReviewInputError('JSON은 항목명과 문자·숫자 값으로 구성한 객체로 올려 주세요.')
                text='\n'.join(f'{k}: {v}' for k,v in value.items())
        else:
            raise ReviewInputError('PDF·DOCX·UTF-8 TXT·JSON을 지원합니다. HWP·이미지 문서는 PDF로 변환해 주세요.')
    except ReviewInputError:
        raise
    except Exception:
        raise ReviewInputError('파일 내용을 읽지 못했습니다. 손상·암호·인코딩을 확인해 주세요.') from None
    text = unicodedata.normalize('NFC', text).replace('\r\n','\n').replace('\r','\n')
    if len(text)>MAX_TEXT:
        raise ReviewInputError('문서 본문이 검토 한도를 넘었습니다. 내용을 잘라 판정하지 않습니다.')
    if '\x00' in text:
        raise ReviewInputError('지원하지 않는 본문 문자입니다.')
    if scrub is not None:
        text = scrub(text)
    if SENSITIVE.search(text):
        raise ReviewInputError('주민등록번호·인증정보를 삭제한 비식별 문서를 올려 주세요.')
    if not text.strip() and not unreadable:
        raise ReviewInputError('읽을 수 있는 본문이 없습니다.')
    return dict(filename=name, text=text, sha256=hashlib.sha256(data).hexdigest(),
                bytes=len(data), format=ext, pages=pages, unreadable_pages=unreadable,
                extraction_complete=not unreadable, signature_verified=False)


def find_values(text, aliases):
    labels = ['[ \\t]*'.join(re.escape(c) for c in alias) for alias in aliases]
    pattern = re.compile(r'^[ \t]*(?:[-•□■]|\d+[.)])?[ \t]*(?:'+ '|'.join(labels)+r')[ \t]*[:：][ \t]*([^\n]*)$', re.M)
    values=[]
    for match in pattern.finditer(text):
        # A newline after a blank label must not capture the next field.
        line=match.group(0).strip()
        value=match.group(1).strip()
        if '\n' in line:
            line=line.split('\n')[-1]
        values.append(dict(value=value, quote=line[:700]))
    return values


def analyze(extracted, scope, registry=None):
    if scope not in SCOPES:
        raise ReviewInputError('지원하는 적용 대상을 선택해 주세요.')
    reg=registry or policy()
    text=extracted['text']
    checks=[]
    for i,(id,label,aliases,quote) in enumerate(FIELD_SPECS):
        required = i<10 or scope=='part_time'
        if i>=10 and scope=='unknown':
            state='scope_required'; found=[]
        elif not required:
            state='not_applicable'; found=[]
        else:
            found=find_values(text,aliases)
            meaningful=[v for v in found if not EMPTY.fullmatch(v['value'])]
            unique={re.sub(r'\s','',v['value']) for v in meaningful}
            if len(unique)>1:
                state='conflict'
            elif meaningful:
                state='identified'
            elif extracted['unreadable_pages']:
                state='unreadable'
            else:
                state='blank' if found else 'not_identified'
        checks.append(dict(id=id,label=label,status=state,required=required,
            document_quotes=[v['quote']for v in found][:6],
            basis=dict(source_id=SOURCE_ID,quote=quote,sha256=SOURCE_SHA),
            suggestion=f'{label}의 기재내용을 확인하고, 빠져 있거나 모호하면 수정본에 명확히 기재해 주세요.'
                       if state not in {'identified','not_applicable'} else None))
    unresolved=[c['id']for c in checks if c['status']not in {'identified','not_applicable'}]
    manual=['서명·날인 및 문서 진위','해당 고용형태·계약·근로조건에 대한 적용 여부','내용의 적정성·참조 문서·별도 승인 필요 여부']
    return dict(checks=checks,unresolved=unresolved,
        status='needs_confirmation'if unresolved or scope=='unknown' or extracted['unreadable_pages'] else 'ready_for_reviewer',
        policy_sha256=reg['sha256'],policy_version=reg['version'],source=reg['reference'],
        extraction={k:v for k,v in extracted.items()if k not in {'text','sha256','filename'}},
        scope=scope,scope_label=SCOPES[scope],manual_checks=manual,
        llm_calls=0,external_upload=False,human_approved=False,ktcs_applicable=False,
        actual_hr_submission=False)
