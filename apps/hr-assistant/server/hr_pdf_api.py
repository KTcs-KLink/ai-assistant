"""Owner-scoped PDF upload/progress/original routes for HR RAG."""
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from fastapi.concurrency import run_in_threadpool

from .benefits_api import current
from . import hr_pdf_rag as pdf, hr_runtime

router=APIRouter(prefix='/api/benefits/hr/documents',tags=['hr-pdf-rag'])


@router.get('')
def listing(session=Depends(current)):
    return dict(items=pdf.listing(pdf.owner(session)),access_scope='SELF')


@router.post('',status_code=202)
async def upload(file:Annotated[UploadFile,File()],session=Depends(current)):
    account=pdf.owner(session)
    hr_runtime.limit('pdf_upload',account,10,300)
    try:
        data=await file.read(pdf.MAX_BYTES+1)
        return await run_in_threadpool(pdf.register,account,file.filename or '',data)
    finally:
        await file.close()


@router.get('/{document_id}')
def status(document_id:str,session=Depends(current)):
    return pdf.get(pdf.owner(session),document_id)


@router.post('/{document_id}/retry',status_code=202)
def retry(document_id:str,session=Depends(current)):
    account=pdf.owner(session)
    hr_runtime.limit('pdf_retry',account,10,300)
    return pdf.retry(account,document_id)


@router.get('/{document_id}/original')
def original(document_id:str,session=Depends(current)):
    account=pdf.owner(session)
    try:
        pdf.snapshot(account,document_id)
        content=pdf.path_for(document_id).read_bytes()
    except ValueError:
        raise HTTPException(409,'등록한 PDF 원본과 현재 파일이 일치하지 않아요.') from None
    return Response(content,media_type='application/pdf',headers={
        'Content-Disposition':'inline; filename="uploaded-reference.pdf"',
        'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
