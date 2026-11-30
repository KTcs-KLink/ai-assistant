"""Public read and upload routes for the published recruitment website."""
import re
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Request, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from . import hr_employee_work as work
from . import hr_recruitment_document_review as review
from . import hr_recruitment_intake as intake
from . import hr_runtime


router = APIRouter(tags=['public-recruitment-intake'])
APPLICATIONS = '/careers/applications'


@router.get('/careers/{notice_id}/application')
def application_form(notice_id: Annotated[str, Path(pattern=r'^[a-f0-9]{32}$')], response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return intake.application_form(notice_id, work.today())


@router.post(APPLICATIONS, status_code=201)
async def applications(request: Request, response: Response):
    as_of = work.today()
    hr_runtime.limit('public_recruitment_intake', request.client.host if request.client else 'unknown', 30, 60)
    if request.headers.get('content-type', '').split(';', 1)[0].lower() != 'multipart/form-data':
        raise HTTPException(415, '홈페이지에서 지원서와 파일을 함께 제출해 주세요.')
    async with request.form(max_files=review.MAX_DOCUMENTS, max_fields=review.MAX_DOCUMENTS + 5,
                            max_part_size=1024) as form:
        keys = {'notice_id', 'notice_revision', 'criteria_sha256', 'contact_email', 'confirmed'}
        if set(form) - (keys | {'files', 'requirement_ids'}) or any(
            len(form.getlist(key)) != 1 or not isinstance(form[key], str) for key in keys
        ):
            raise HTTPException(422, '공고, 이메일과 서류 제출 여부를 확인해 주세요.')
        notice_id = form['notice_id']
        revision = form['notice_revision']
        criteria_sha = form['criteria_sha256']
        if (not re.fullmatch(r'[a-f0-9]{32}', notice_id) or not re.fullmatch(r'[1-9][0-9]{0,8}', revision)
                or not re.fullmatch(r'[a-f0-9]{64}', criteria_sha) or form['confirmed'] != 'true'):
            raise HTTPException(422, '공고 기준과 개인정보 수집 안내를 다시 확인해 주세요.')
        uploads = form.getlist('files')
        requirement_ids = form.getlist('requirement_ids')
        if len(uploads) != len(requirement_ids) or any(
            not isinstance(file, UploadFile) or not file.filename or len(file.filename) > 255
            or not isinstance(requirement, str) for file, requirement in zip(uploads, requirement_ids)
        ):
            raise HTTPException(422, '선택한 서류 종류와 파일을 확인해 주세요.')
        size = 0
        files = []
        for file, requirement in zip(uploads, requirement_ids):
            contents = await file.read(review.MAX_FILE + 1)
            size += len(contents)
            if len(contents) > review.MAX_FILE or size > intake.MAX_WEB_BYTES:
                raise HTTPException(413, '파일당 5MB, 전체 8MB 이하로 올려 주세요.')
            files.append(intake.Attachment(file.filename, contents, requirement))
        receipt = await run_in_threadpool(intake.receive, notice_id, int(revision), as_of,
                                          form['contact_email'], files, expected_sha=criteria_sha)
    response.headers['Cache-Control'] = 'no-store'
    if receipt['duplicate']:
        response.status_code = 200
    return receipt
