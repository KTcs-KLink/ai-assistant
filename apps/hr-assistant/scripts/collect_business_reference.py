"""Retain the two ordinary download links found on the official rule page.

These are references for an independently authored K:LINK expense form; neither
the public-sector rule nor its approval/payout limits are applied to KTcs.
"""
import hashlib
import io
import json
from pathlib import Path
import zipfile

import httpx

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'operations/business_data'
SOURCE='https://www.law.go.kr/LSW/admRulLsInfoP.do?admRulSeq=2100000281370'
FILES={'pdf':'166474319','hwp':'166474315'}


def main():
    records={}
    with httpx.Client(timeout=40,follow_redirects=True) as client:
        for extension,identifier in FILES.items():
            url='https://www.law.go.kr/LSW/flDownload.do'
            response=client.get(url,params={'flSeq':identifier,'flNm':'[별지 37] 일반 지출결의서','bylClsCd':'200203'})
            response.raise_for_status();blob=response.content
            if extension=='hwp' and blob.startswith(b'PK'):
                with zipfile.ZipFile(io.BytesIO(blob)) as archive:
                    if archive.read('mimetype')!=b'application/hwp+zip' or 'Contents/section0.xml' not in archive.namelist():
                        raise ValueError('Unexpected HWPX document structure')
                extension='hwpx'
            signature=b'%PDF-' if extension=='pdf' else bytes.fromhex('d0cf11e0a1b11ae1')
            if extension=='hwpx':signature=b'PK'
            if not blob.startswith(signature):raise ValueError('Official reference has an unexpected file format')
            path=DATA/'references'/('expense-general.'+extension);path.parent.mkdir(exist_ok=True)
            if path.exists() and path.read_bytes()!=blob:raise ValueError('Retained reference changed; review before replacement')
            path.write_bytes(blob)
            records[extension]=dict(path=path.relative_to(DATA).as_posix(),url=str(response.url),status=response.status_code,
                                    content_type=response.headers.get('content-type'),bytes=len(blob),sha256=hashlib.sha256(blob).hexdigest())
    record=dict(version='klink-form-library-20261122-v1',references={
        'expense':dict(title='일반 지출결의서',publisher='행정안전부 / 국가법령정보센터',source_url=SOURCE,
                       source_version='지방자치단체 회계관리에 관한 훈령 · 2026-07-06 시행 · 행정안전부훈령 제446호 · 별지 제37호',
                       retrieved_on='2026-11-22',role='PUBLIC_REFERENCE_ONLY',files=records)})
    (DATA/'expanded_sources.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(public_reference_files=2,files=records,database_writes=0),ensure_ascii=False))


if __name__=='__main__':main()
