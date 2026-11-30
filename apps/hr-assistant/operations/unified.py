"""One local entry point for actual HR, calculators and operations.

The encoder and core remain separate workers, with one pinned configuration.
No upstream host or file path can be supplied by a browser request.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re

import httpx
from server import hr_data_policy
from server.hr_paths import WORKSPACE
from fastapi import Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from .service import app, UPSTREAM, permission
from .business_api import router as business_router
from .hr_appointment_api import router as appointment_router
from . import ai_observe

app.include_router(business_router)
app.include_router(appointment_router)

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = WORKSPACE/'outputs/klink_hr_unified_20261110'
DIST_NAME = os.getenv('KLINK_UNIFIED_DIST_NAME', 'dist')
if not re.fullmatch(r'dist(?:-[a-z0-9-]{1,48})?', DIST_NAME):
    raise ValueError('Invalid local frontend build directory.')
DIST = ROOT / 'web' / DIST_NAME
DROP_HEADERS = {'host','content-length','connection','transfer-encoding','content-encoding','keep-alive','upgrade','x-klink-core-spans'}


def summary(name):
    path = Path(os.getenv('KLINK_UNIFIED_DATA_DIR',str(ARTIFACTS/'data'))) if name=='data' else Path(os.getenv('KLINK_UNIFIED_GOLD_DIR',str(ARTIFACTS/'golden')))
    path = path / ('local-review-summary.json' if name=='golden' and os.getenv('KLINK_HR_LIVE_561')=='1' else 'summary.json')
    if not path.is_file():
        return dict(status='NOT_PREPARED')
    data = json.loads(path.read_text(encoding='utf-8'))
    if os.getenv('KLINK_HR_LIVE_561') == '1':
        if name == 'data':
            data = {**data, 'original_current_sources':data['prior_active'],
                'newly_connected_to_current':data['new_active_sources'],'removed_from_current':data['baseline_structure_holds'],
                'scope_held_candidates':data['remaining_inactive'],'new_document_embeddings':data.get('new_document_embeddings',data['document_reembedding'])}
        else:
            data = {**data,'questions':data['total_cases'],'code_checked_draft_ready_cases':data['local_review_draft_ready_cases'],
                'held_cases':data['remaining_draft_hold_cases']}
    # Return only public summary fields, never source paths, requests or keys.
    return {k:v for k,v in data.items() if not any(word in k.lower() for word in ('path','secret','key','request_payload','provider_response'))}


@app.get('/api/control/unified-status')
def unified_status(s=Depends(permission('health'))):
    preservation = ARTIFACTS / 'data/preservation-after.json'
    if os.getenv('KLINK_HR_LIVE_561') == '1':
        from server.hr_live_data import WORKSPACE
        preservation = WORKSPACE/'outputs/klink_hr_live_561_20261115/preservation-after.json'
    if os.getenv('KLINK_HR_INTEGRATED') == '1':
        preservation = WORKSPACE/'outputs/klink_hr_service_integration_20261116/preservation-after.json'
    if os.getenv('KLINK_HR_DOMAIN_CONNECTION')=='1':
        from server.hr_domain_connection import OUT
        preservation=OUT/'verification/preservation-after.json'
    if os.getenv('KLINK_HR_REVIEW_EXPANSION')=='1':
        from server.hr_review_expansion import OUT
        preservation=OUT/'verification/preservation-after.json'
    record = json.loads(preservation.read_text(encoding='utf-8')) if preservation.is_file() else {}
    return dict(app='KLINK_HR_UNIFIED', data=summary('data'), golden=summary('golden'),
                preservation=dict(status='PASSED' if record.get('passed') else 'PENDING_FINAL_CHECK',
                                  checked_files=record.get('files_checked',record.get('protected_files')),
                                  changed_files=record.get('changed_files',len(record.get('changed_or_missing',[])) if record.get('passed') else None)),
                company='KEPCO', ktcs_applicable=False, human_approved=False,
                supabase_ingestion='HOLD', production_ready=False)


@app.get('/api/unified/health')
async def health():
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=8) as client:
            response = await client.get(UPSTREAM + '/api/benefits/hr/capabilities')
            core = response.json() if response.status_code == 200 else {}
    except (httpx.HTTPError, ValueError):
        core = {}
    return dict(app='KLINK_HR_UNIFIED', version='2026-11-10', ready=core.get('unified') is True and core.get('unified_prepared') is True and core.get('unified_data_manifest_sha256')==os.getenv('KLINK_UNIFIED_DATA_SHA'),
                instance=os.getenv('KLINK_UNIFIED_INSTANCE'),
                profile=os.getenv('KLINK_UNIFIED_PROFILE'),data_manifest_sha256=os.getenv('KLINK_UNIFIED_DATA_SHA'),
                core=core, supabase_ingestion='HOLD', external_database_writes=0, data_policy=hr_data_policy.public(),
                document_review=dict(enabled=not hr_data_policy.reference_only(),version='kepco-contract-precheck-20261116-v1',
                                     source_company='KEPCO',official_submission=False,external_upload=False),
                company='KEPCO', ktcs_applicable=False, human_approved=False)


async def forward(request: Request):
    path = request.url.path
    if not (path.startswith('/api/benefits/') or path.startswith('/api/calculators/') or
            path in {'/leave-calculator','/leave-calculator.js','/leave-calculator.css',
                     '/work-allowance-calculator','/work-allowance-calculator.js','/work-allowance-calculator.css'}):
        raise HTTPException(404)
    headers = {k:v for k,v in request.headers.items() if k.lower() not in DROP_HEADERS}
    headers['origin'] = UPSTREAM
    if getattr(request.state, 'share_access', False):
        from .share_access import INVITE_COOKIE

        headers.pop('authorization', None)
        headers['cookie'] = '; '.join(item.strip() for item in headers.get('cookie', '').split(';')
                                     if item.strip() and item.strip().split('=', 1)[0] != INVITE_COOKIE)
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=570, follow_redirects=False) as client:
            upstream = await client.request(request.method, UPSTREAM+path,
                                            params=request.query_params, headers=headers,
                                            content=await request.body())
    except httpx.HTTPError:
        raise HTTPException(503, '인사 서비스 연결을 확인해야 해요.') from None
    if ai_observe.kind_for(path,request.method) and 'application/json' in upstream.headers.get('content-type',''):
        try:
            ai_observe.capture_response(request,upstream.headers,upstream.json())
        except ValueError:
            pass
    response = Response(upstream.content, status_code=upstream.status_code)
    for name,value in upstream.headers.multi_items():
        if name.lower() not in DROP_HEADERS:
            response.headers.append(name,value)
    return response


@app.get('/leave-calculator')
@app.get('/work-allowance-calculator')
def chat_calculator_entry():
    return RedirectResponse('/hr/assistant', status_code=307)


app.add_api_route('/api/benefits/{rest:path}', forward, methods=['GET','POST','PUT','PATCH','DELETE','OPTIONS'])
app.add_api_route('/api/calculators/{rest:path}', forward, methods=['GET','POST','OPTIONS'])
for path in ['/leave-calculator','/leave-calculator.js','/leave-calculator.css',
             '/work-allowance-calculator','/work-allowance-calculator.js','/work-allowance-calculator.css']:
    app.add_api_route(path, forward, methods=['GET'])


@app.get('/')
def home():
    return RedirectResponse('/hr/assistant')


@app.get('/{path:path}', include_in_schema=False)
def frontend(path: str):
    if path.startswith('api/'):
        raise HTTPException(404)
    candidate = (DIST/path).resolve()
    if candidate.is_relative_to(DIST.resolve()) and candidate.is_file():
        return FileResponse(candidate)
    if path in {'hr','careers'} or path.startswith(('hr/','careers/')):
        index = DIST/'index.html'
        if index.is_file():
            headers = {'Cache-Control':'no-store'}
            if path == 'careers' or path.startswith('careers/'):
                headers['X-Robots-Tag'] = 'noindex, nofollow'
            return FileResponse(index, headers=headers)
    raise HTTPException(404, '화면 빌드가 준비되지 않았어요.')


if share_origin := os.getenv('KLINK_SHARE_ORIGIN'):
    from .share_access import install

    install(app, share_origin, os.environ['KLINK_SHARE_LOCAL_ORIGIN'],
            UPSTREAM, os.environ['KLINK_HR_PERSONAL_DIRECTORY'])
