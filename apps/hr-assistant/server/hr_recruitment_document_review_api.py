"""Authenticated D01-01 submission review and supplement mail routes."""
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Path, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import hr_runtime
from . import hr_recruitment_document_review as review
from . import hr_recruitment_batch_email as batch_mail
from . import hr_recruitment_qualification as qualification
from . import hr_recruitment_triage as triage
from .benefits_api import staff_identity

router = APIRouter(prefix=review.BASE, tags=['recruitment-document-review'])
Id = Annotated[str, Field(pattern=r'^[a-f0-9]{32}$')]
Sha = Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)


class Application(Strict):
    notice_id: Id
    notice_revision: int = Field(ge=1, strict=True)
    criteria_sha256: Sha
    candidate_reference: str = Field(min_length=1, max_length=60)
    confirmed: bool = Field(strict=True)


class Assessment(Strict):
    criteria_sha256: Sha
    use_model: bool = Field(default=False, strict=True)


class Confirmation(Strict):
    confirmed: bool = Field(strict=True)


class Assignment(Confirmation):
    requirement_id: str = Field(pattern=r'^(D[1-9][0-9]*|OTHER)$', max_length=8)


class HumanReview(Confirmation):
    input_fingerprint: Sha


class QualificationWeight(Strict):
    rule_id: Annotated[str, Field(pattern=r'^Q[1-9][0-9]*$')]
    points: int = Field(ge=0, le=100, strict=True)


class QualificationWeights(Confirmation):
    criteria_sha256: Sha
    rule_set_sha256: Sha
    expected_revision: int = Field(ge=0, strict=True)
    points: list[QualificationWeight]


class SupplementEmail(HumanReview):
    draft_sha256: Sha
    recipient: str = Field(min_length=3, max_length=254)


class BatchMailPreview(Strict):
    criteria_sha256: Sha
    application_ids: list[Id] = Field(min_length=1, max_length=batch_mail.MAX_BATCH)


class BatchMailEntry(Strict):
    application_id: Id
    input_fingerprint: Sha
    draft_sha256: Sha
    recipient: str = Field(min_length=3, max_length=254)


class BatchMailSend(Confirmation):
    criteria_sha256: Sha
    entries: list[BatchMailEntry] = Field(min_length=1, max_length=batch_mail.MAX_BATCH)


def identity(response: Response, principal=Depends(staff_identity)):
    response.headers['Cache-Control'] = 'no-store'
    review.authorize(principal)
    return principal


@router.get('/catalog')
def catalog(account=Depends(identity)):
    return review.catalog(account)


@router.get('/notices/{notice_id}/versions/{notice_revision}/triage')
def list_triage(notice_id: Id, notice_revision: Annotated[int, Path(ge=1)],
                criteria_sha256: Annotated[str, Query(pattern=r'^[a-f0-9]{64}$')], account=Depends(identity)):
    hr_runtime.limit('recruitment_triage', account['id'], 10, 60)
    return triage.list_applications(account, notice_id, notice_revision, criteria_sha256)


@router.post('/notices/{notice_id}/versions/{notice_revision}/qualification-weights')
def save_qualification_weights(notice_id: Id, notice_revision: Annotated[int, Path(ge=1)],
                               payload: QualificationWeights, account=Depends(identity)):
    return qualification.save_weight_plan(
        account, notice_id, notice_revision, payload.criteria_sha256, payload.rule_set_sha256,
        payload.expected_revision, [item.model_dump() for item in payload.points], payload.confirmed,
    )


@router.post('/notices/{notice_id}/versions/{notice_revision}/supplement-email-batch/preview')
def preview_batch_mail(notice_id: Id, notice_revision: Annotated[int, Path(ge=1)],
                       payload: BatchMailPreview, account=Depends(identity)):
    hr_runtime.limit('recruitment_batch_mail_preview', account['id'], 24, 60)
    return batch_mail.preview(account, notice_id, notice_revision, payload.criteria_sha256, payload.application_ids)


@router.post('/notices/{notice_id}/versions/{notice_revision}/supplement-email-batch/send')
def send_batch_mail(notice_id: Id, notice_revision: Annotated[int, Path(ge=1)],
                    payload: BatchMailSend, account=Depends(identity)):
    hr_runtime.limit('recruitment_batch_mail_send', account['id'], 12, 60)
    return batch_mail.send(account, notice_id, notice_revision, payload.criteria_sha256,
                           [entry.model_dump() for entry in payload.entries], payload.confirmed)


@router.post('/applications')
def create(payload: Application, account=Depends(identity)):
    hr_runtime.limit('recruitment_intake', account['id'], 30, 60)
    return review.create_application(account, payload.notice_id, payload.notice_revision,
                                     payload.criteria_sha256, payload.candidate_reference, payload.confirmed)


@router.get('/applications/{application_id}')
def application(application_id: Id, account=Depends(identity)):
    return review.get_application(account, application_id)


@router.get('/applications/{application_id}/qualification-evidence')
def qualification_evidence(application_id: Id,
                           criteria_sha256: Annotated[str, Query(pattern=r'^[a-f0-9]{64}$')],
                           input_fingerprint: Annotated[str, Query(pattern=r'^[a-f0-9]{64}$')],
                           account=Depends(identity)):
    return qualification.evidence_for_application(account, application_id, criteria_sha256, input_fingerprint)


@router.post('/documents')
async def upload(application_id: Annotated[Id, Form()], requirement_id: Annotated[str, Form(max_length=8)],
                 confirmed: Annotated[bool, Form()], file: UploadFile = File(...), account=Depends(identity)):
    hr_runtime.limit('recruitment_upload', account['id'], 20, 60)
    review.get_application(account, application_id)
    try:
        data = await file.read(review.MAX_FILE + 1)
        return await run_in_threadpool(review.add_document, account, application_id, requirement_id,
                                      file.filename or '', data, confirmed)
    finally:
        await file.close()


@router.post('/applications/{application_id}/documents/{document_id}/remove')
def remove(application_id: Id, document_id: Id, payload: Confirmation, account=Depends(identity)):
    return review.remove_document(account, application_id, document_id, payload.confirmed)


@router.post('/applications/{application_id}/documents/{document_id}/assign')
def assign(application_id: Id, document_id: Id, payload: Assignment, account=Depends(identity)):
    return review.assign_document(account, application_id, document_id, payload.requirement_id, payload.confirmed)


@router.get('/documents/{document_id}/original')
def original(document_id: Id, account=Depends(identity)):
    data, mime = review.original(account, document_id)
    extension = {'application/pdf':'.pdf', 'text/plain':'.txt', 'image/png':'.png', 'image/jpeg':'.jpg',
                 'application/vnd.openxmlformats-officedocument.wordprocessingml.document':'.docx'}[mime]
    return Response(data, media_type=mime, headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
                                                   'Content-Disposition': 'attachment; filename="submission-' + document_id + extension + '"'})


@router.post('/applications/{application_id}/assessments')
def assess(application_id: Id, payload: Assessment, account=Depends(identity)):
    hr_runtime.limit('recruitment_assess', account['id'], 8, 60)
    return review.assess(account, application_id, payload.criteria_sha256, payload.use_model)


@router.get('/assessments/{assessment_id}')
def assessment(assessment_id: Id, account=Depends(identity)):
    return review.get_assessment(account, assessment_id)


@router.post('/assessments/{assessment_id}/review')
def confirm(assessment_id: Id, payload: HumanReview, account=Depends(identity)):
    return review.record_human_review(account, assessment_id, payload.input_fingerprint, payload.confirmed)


@router.post('/assessments/{assessment_id}/supplement-email')
def send_supplement_email(assessment_id: Id, payload: SupplementEmail, account=Depends(identity)):
    hr_runtime.limit('recruitment_supplement_email', account['id'], 8, 60)
    return review.send_supplement_email(
        account, assessment_id, payload.input_fingerprint, payload.draft_sha256, payload.recipient, payload.confirmed,
    )
