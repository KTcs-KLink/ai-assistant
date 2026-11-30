"""Requests create Gmail inquiry drafts; only a separate authenticated human approval sends."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from .benefits_api import current
from . import hr_identity, hr_outreach as outreach


class PrivateInputRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handle(request):
            try:
                return await original(request)
            except RequestValidationError:
                return JSONResponse(status_code=422, headers={'Cache-Control':'no-store'},
                                    content={'detail':'입력 형식을 확인해 주세요. 문의 내용과 승인 정보는 오류에 표시하지 않습니다.'})
        return handle


router = APIRouter(prefix='/outreach', tags=['inquiry-outreach'], route_class=PrivateInputRoute)
ItemId = Annotated[str, Field(pattern=r'^[0-9a-f]{32}$')]


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)


class Turn(Strict):
    role: Literal['user', 'assistant']
    text: str = Field(min_length=1, max_length=6000)


class Prepare(Strict):
    turns: list[Turn] = Field(min_length=1, max_length=12)


class Update(Strict):
    revision: int = Field(ge=1)
    department_id: str = Field(pattern=r'^[a-z][a-z0-9_-]{1,39}$')
    subject: str = Field(min_length=1, max_length=160)
    body: str = Field(min_length=1, max_length=6000)


class Review(Strict):
    revision: int = Field(ge=1)
    reviewed_open_questions: Literal[True]


class Send(Strict):
    revision: int = Field(ge=1)
    review_token: str = Field(pattern=r'^[0-9a-f]{64}$')
    content_digest: str = Field(pattern=r'^[0-9a-f]{64}$')
    approved: Literal[True]


def identity(response: Response, session=Depends(current)):
    response.headers['Cache-Control'] = 'no-store'
    return hr_identity.principal(session)


@router.get('/catalog')
def catalog(owner=Depends(identity)):
    return outreach.catalog(owner)


@router.post('/drafts')
async def prepare(payload: Prepare, owner=Depends(identity)):
    return await run_in_threadpool(outreach.prepare, owner, [turn.model_dump() for turn in payload.turns])


@router.get('/drafts/{item_id}')
def get(item_id: ItemId, owner=Depends(identity)):
    return outreach.get(owner, item_id)


@router.put('/drafts/{item_id}')
def update(item_id: ItemId, payload: Update, owner=Depends(identity)):
    return outreach.update(owner, item_id, **payload.model_dump())


@router.post('/drafts/{item_id}/review')
def review(item_id: ItemId, payload: Review, owner=Depends(identity)):
    return outreach.review(owner, item_id, payload.revision)


@router.post('/drafts/{item_id}/send')
async def send(item_id: ItemId, payload: Send, owner=Depends(identity)):
    return await run_in_threadpool(outreach.send, owner, item_id, payload.revision, payload.review_token, payload.content_digest, payload.approved)
