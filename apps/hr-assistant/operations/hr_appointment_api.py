"""HR administrator entry points for the local appointment workflow."""

import asyncio
import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from server import hr_appointment_ops as ops, hr_appointment_sheet as sheet, hr_employee_work as work
from .public_form_pdf import render_appointment
from .service import Strict, permission


ROOT = '/api/control/admin/appointments'
router = APIRouter(prefix=ROOT, tags=['local-hr-appointments'])
reviewer = Depends(permission('cases'))
Identifier = Annotated[str, Field(pattern=r'^[0-9a-f]{32}$')]
LOG = logging.getLogger(__name__)


class Confirm(Strict):
    confirmed: Literal[True]


class Notice(Confirm):
    scope: Literal['self', 'staff', 'withdraw']


class Review(Confirm):
    decision: Literal['approved', 'returned']
    revisions: dict[Identifier, int] = Field(min_length=1, max_length=ops.MAX_ROWS)


class Draft(Strict):
    employee_id: str = Field(max_length=40)
    day: str = Field(max_length=25)
    department: str = Field(max_length=100)
    position: str = Field(max_length=100)
    role: str = Field(max_length=100)
    reason: str = Field(max_length=800)


@router.get('')
def board(session=reviewer):
    return ops.board()


@router.get('/roster')
def roster(session=reviewer):
    return ops.roster(work.today())


@router.post('/draft')
def draft(payload: Draft, session=reviewer):
    return ops.prepare_batch([dict(row=1, **payload.model_dump())], session['actor'], work.today())


@router.get('/template')
def template(session=reviewer):
    raise HTTPException(404, '배포 기관의 발령 일괄 등록용 엑셀 원본을 확인하지 못했어요.')


def check_xlsx(filename, data, actor):
    return ops.prepare_batch(sheet.workbook_rows(filename, data), actor, work.today())


@router.post('/batch-preview')
async def import_preview(file: Annotated[UploadFile, File()], session=reviewer):
    try:
        data = await file.read(sheet.MAX_BYTES+1)
        return await run_in_threadpool(check_xlsx, file.filename or '', data, session['actor'])
    finally:
        await file.close()


@router.post('/batches/{identifier}/submit')
def submit_batch(identifier: Identifier, payload: Confirm, session=reviewer):
    return ops.submit_batch(identifier, session['actor'], work.today())


@router.get('/batches/{identifier}')
def batch(identifier: Identifier, session=reviewer):
    return ops.get_batch(identifier)


@router.post('/batches/{identifier}/review')
def batch_review(identifier: Identifier, payload: Review, session=reviewer):
    return ops.review_batch(identifier, payload.revisions, payload.decision, session['actor'])


@router.get('/items/{item}')
def detail(item: Identifier, session=reviewer):
    return ops.detail(item)


@router.get('/items/{item}/document')
def document(item: Identifier, session=reviewer):
    plan = ops.detail(item)
    if not ops.approved_posting(plan):
        raise HTTPException(409, '승인되어 반영을 예약했거나 반영된 발령의 통지서를 내려받을 수 있어요.')
    return Response(render_appointment(plan), media_type='application/pdf',
                    headers={'Content-Disposition': 'attachment; filename="appointment-notice.pdf"',
                             'Cache-Control': 'no-store'})


@router.post('/items/{item}/notice')
def notice(item: Identifier, payload: Notice, session=reviewer):
    scope = None if payload.scope == 'withdraw' else payload.scope
    return ops.set_notice(item, scope, session['actor'])


@router.post('/items/{item}/cancel')
def cancel(item: Identifier, payload: Confirm, session=reviewer):
    return ops.cancel_schedule(item, session['actor'])


async def process_appointments():
    while True:
        try:
            await run_in_threadpool(lambda: ops.apply_due(work.today()))
        except (HTTPException, ValueError, KeyError, OSError) as error:
            LOG.warning('Local appointment processing will retry (%s)', type(error).__name__)
        await asyncio.sleep(10)
