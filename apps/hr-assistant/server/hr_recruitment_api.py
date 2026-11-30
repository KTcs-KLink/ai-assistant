"""Authenticated recruitment drafting and public careers routes."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, UUID4, ValidationError
from starlette.concurrency import run_in_threadpool

from . import hr_employee_work as work, hr_form_fill, hr_recruitment, hr_runtime
from . import hr_recruitment_autofill as autofill
from . import hr_recruitment_custom as custom
from . import hr_recruitment_media as media
from . import hr_recruitment_templates as templates
from .benefits_api import staff_identity
from .hr_recruitment_intake_api import router as intake_router


router = APIRouter(prefix='/api/benefits/hr',tags=['local-recruitment'])
router.include_router(intake_router)
NoticeId = Annotated[str,Field(pattern=r'^[0-9a-f]{32}$')]
Revision = Annotated[int,Field(ge=1)]
Theme = Literal['auto','signature','midnight','paper']


class Prompt(BaseModel):
    model_config = ConfigDict(extra='forbid',hide_input_in_errors=True)
    prompt: str = Field(min_length=2,max_length=hr_form_fill.MAX_TEXT)
    notice_id: NoticeId | None = None
    revision: Revision | None = None
    request_id: UUID4 | None = None
    template: Literal['jobkorea','jobkorea_custom'] | None = None


class Edit(BaseModel):
    model_config = ConfigDict(extra='forbid',hide_input_in_errors=True)
    values: dict[str,str] = Field(max_length=hr_recruitment.MAX_CUSTOM_FIELDS)
    theme: Theme | None = None
    revision: Revision
    request_review: bool = Field(default=False,validation_alias=AliasChoices('request_review','publish'))
    reference_id: Annotated[str, Field(pattern=r'^\d{8}$')] | None = None


class MediaEdit(Edit):
    notice_id: NoticeId
    remove_benefits_image: bool = False


class RevisionAction(BaseModel):
    model_config = ConfigDict(extra='forbid',hide_input_in_errors=True)
    revision: Revision


@router.post('/work/recruitment')
def draft(payload: Prompt, response: Response, identity=Depends(staff_identity)):
    response.headers['Cache-Control'] = 'no-store'
    if (payload.notice_id is None) != (payload.revision is None):
        raise HTTPException(422,'수정할 채용공고와 초안 버전을 함께 확인해 주세요.')
    if payload.notice_id and (payload.request_id or payload.template):
        raise HTTPException(422,'새 공고 작성과 기존 공고 수정은 각각 요청해 주세요.')
    hr_runtime.limit('recruitment_draft',identity['id'],25,60)
    as_of = work.today()
    prior = None
    if payload.notice_id:
        prior = hr_recruitment.owned_notice(identity,as_of,payload.notice_id)
        allowed = {'draft','returned','approved'} if (prior.get('design') or {}).get('custom_recruitment') else {'draft','pending_review','returned'}
        if prior['revision'] != payload.revision or prior['status'] not in allowed:
            raise HTTPException(409,'공고 상태가 바뀌었어요. 최신 초안에서 다시 시도해 주세요.')
    customized = payload.template=='jobkorea_custom' or bool(prior and (prior.get('design') or {}).get('custom_recruitment'))
    if customized:
        intent = bool(prior and custom.REVIEW.fullmatch(payload.prompt.strip()))
        content, template_choice = templates.selection(payload.prompt)
        values, issues = ({},[]) if intent else custom.parse(
            content,prior['values'] if prior else {},hr_recruitment.LABELS,hr_recruitment.ALL_FIELDS,
            as_of,autofill.role_from_reply,hr_recruitment.preserve_pay_unit)
        return hr_recruitment.save_notice(identity,as_of,values,intent=intent,notice_id=payload.notice_id,
            revision=payload.revision or 0,issues=issues,request_id=payload.request_id.hex if payload.request_id else None,
            customized=True,template_choice=template_choice)
    jobkorea_start = prior is None and (
        payload.template == 'jobkorea' or bool(hr_recruitment.JOBKOREA_TEMPLATE_REQUEST.search(payload.prompt))
    )
    jobkorea_template = jobkorea_start or bool(prior and (prior.get('design') or {}).get('jobkorea_template'))
    role_reply = autofill.role_from_reply(payload.prompt) if prior and not prior['values'].get('role') else None
    if role_reply:
        values,theme,intent,issues = {'role':role_reply},None,False,[]
    else:
        values,theme,intent,issues = hr_recruitment.prepare_prompt(
            payload.prompt,as_of,continuation=bool(prior),previous_missing=prior['missing'] if prior else (),
            jobkorea_template=jobkorea_template)
    if not prior and (not values or payload.template == 'jobkorea'):
        intent = False

    existing = {**(prior['values'] if prior else {}),**values}
    proposals = None
    wants_copy = set(values)=={'role'} or jobkorea_template and any(
        key not in existing for key in autofill.RoleCopy.model_fields)
    if (role := autofill.role_from_reply(values.get('role',''))) and wants_copy and not issues:
        if not prior or not prior['values'].get('role'):
            hr_recruitment.checked_values(values)
            proposals = {}
            for key,copy in autofill.generate(role).items():
                if key not in autofill.RoleCopy.model_fields or key in existing or not copy or '://' in copy:
                    continue
                try:
                    proposals.update(hr_recruitment.checked_values({key:copy}))
                except HTTPException:
                    continue
            intent = False
            if not proposals:
                issues.append('직무에 맞는 문구를 자동으로 작성하지 못했어요. 양식에서 내용을 보완할 수 있어요.')
    return hr_recruitment.save_notice(identity,as_of,values,theme,intent,
        notice_id=payload.notice_id,revision=payload.revision or 0,issues=issues,
        request_id=payload.request_id.hex if payload.request_id else None,
        reference_id=hr_recruitment.requested_reference(payload.prompt),role_proposals=proposals,
        jobkorea_template=jobkorea_start)


@router.get('/work/recruitment')
def latest_notice(response: Response, identity=Depends(staff_identity)):
    response.headers['Cache-Control'] = 'no-store'
    return dict(notice=hr_recruitment.latest_notice(identity,work.today()))


@router.get('/work/recruitment/archive')
def archive(response: Response, identity=Depends(staff_identity)):
    response.headers['Cache-Control'] = 'no-store'
    return dict(items=hr_recruitment.archive(identity))


@router.get('/work/recruitment/templates', dependencies=[Depends(staff_identity)])
def recruitment_templates(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return dict(items=[templates.reference(item) for item in templates.list_versions()])


@router.get('/work/recruitment/references', dependencies=[Depends(staff_identity)])
def reference_catalog(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return dict(items=hr_recruitment.references())


@router.post('/work/recruitment/edit-media')
async def edit_media(
    edit: Annotated[str,Form(max_length=32768)], response: Response,
    cover: Annotated[UploadFile | None,File()]=None, benefits: Annotated[UploadFile | None,File()]=None,
    identity=Depends(staff_identity),
):
    response.headers['Cache-Control'] = 'no-store'
    hr_runtime.limit('recruitment_draft',identity['id'],25,60)
    try:
        payload = MediaEdit.model_validate_json(edit)
    except ValidationError:
        raise HTTPException(422,'채용공고에 저장할 내용을 확인해 주세요.') from None
    as_of = work.today()
    prior = await run_in_threadpool(hr_recruitment.owned_notice,identity,as_of,payload.notice_id)
    if prior['revision'] != payload.revision or prior['status'] not in {'draft','pending_review','returned'}:
        raise HTTPException(409,'공고 상태가 바뀌었어요. 최신 초안에서 다시 시도해 주세요.')
    uploads = {}
    for kind,file in (('cover',cover),('benefits',benefits)):
        if file is None:
            continue
        try:
            data = await file.read(media.MAX_IMAGE_SIZE+1)
            uploads[kind] = await run_in_threadpool(media.prepare_upload,data)
        except media.ArtworkError as error:
            if str(error) == 'invalid_size':
                raise HTTPException(413,'이미지 한 장은 5MB 이하로 올려 주세요.') from None
            raise HTTPException(422,'정상적인 JPG, PNG 또는 WebP 이미지로 올려 주세요.') from None
        finally:
            await file.close()
    return await run_in_threadpool(hr_recruitment.save_notice,identity,as_of,payload.values,payload.theme,
        intent=True if payload.request_review else None,notice_id=payload.notice_id,revision=payload.revision,
        replace=True,reference_id=payload.reference_id,uploads=uploads,remove_benefits_image=payload.remove_benefits_image)


@router.get('/work/recruitment/{notice_id}')
def current_notice(notice_id: NoticeId, response: Response, identity=Depends(staff_identity)):
    response.headers['Cache-Control'] = 'no-store'
    return hr_recruitment.owned_notice(identity,work.today(),notice_id)


@router.put('/work/recruitment/{notice_id}')
def edit(notice_id: NoticeId, payload: Edit, response: Response, identity=Depends(staff_identity)):
    response.headers['Cache-Control'] = 'no-store'
    hr_runtime.limit('recruitment_draft',identity['id'],25,60)
    return hr_recruitment.save_notice(identity,work.today(),payload.values,payload.theme,
        intent=True if payload.request_review else None,notice_id=notice_id,revision=payload.revision,
        replace=True,reference_id=payload.reference_id)


@router.post('/work/recruitment/{notice_id}/image')
def regenerate(notice_id: NoticeId, payload: RevisionAction, response: Response, identity=Depends(staff_identity)):
    response.headers['Cache-Control'] = 'no-store'
    hr_runtime.limit('recruitment_draft',identity['id'],25,60)
    return hr_recruitment.save_notice(identity,work.today(),{},notice_id=notice_id,revision=payload.revision,
                                      regenerate=True)


def artwork_response(notice_id, image_id, *, download=False, **scope):
    payload,mime,slot = hr_recruitment.image_bytes(notice_id,image_id,**scope)
    headers = {'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'}
    if download:
        extension = {'image/webp':'webp','image/png':'png','image/jpeg':'jpg'}.get(mime,'img')
        headers['Content-Disposition'] = f'attachment; filename="recruitment-{notice_id[:8]}-{slot}.{extension}"'
    return Response(payload,media_type=mime,headers=headers)


@router.get('/work/recruitment/{notice_id}/image/{image_id}')
def private_image(notice_id: NoticeId, image_id: NoticeId, identity=Depends(staff_identity)):
    return artwork_response(notice_id,image_id,identity=identity)


@router.post('/work/recruitment/{notice_id}/withdraw')
def withdraw(notice_id: NoticeId, payload: RevisionAction, response: Response, identity=Depends(staff_identity)):
    response.headers['Cache-Control'] = 'no-store'
    return hr_recruitment.withdraw(identity,work.today(),notice_id,payload.revision)


@router.get('/careers')
def careers(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return dict(items=hr_recruitment.public_notices(work.today()),synthetic=True)


@router.get('/careers/{notice_id}')
def notice(notice_id: NoticeId, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return hr_recruitment.public_notices(work.today(),notice_id)


@router.get('/careers/{notice_id}/image/{image_id}')
def public_image(notice_id: NoticeId, image_id: NoticeId, download: bool = False):
    return artwork_response(notice_id,image_id,download=download)
