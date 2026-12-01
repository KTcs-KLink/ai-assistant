"""Stateless manual work-allowance routes alongside the leave calculator."""
from pathlib import Path
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

try:
    from . import work_allowance as calc
    from .leave_api import HEADERS
except ImportError:
    import work_allowance as calc
    from leave_api import HEADERS

router=APIRouter(tags=["work-allowance-calculator"])
HERE=Path(__file__).resolve().parent


@router.get("/api/calculators/work-allowance/rules")
def get_rules():
    return JSONResponse(calc.rules(),headers=HEADERS)


@router.post("/api/calculators/work-allowance")
def calculate(data:calc.WorkInput,request:Request):
    if request.headers.get("sec-fetch-site")=="cross-site":
        raise HTTPException(403,"허용되지 않은 계산 요청입니다.")
    try:
        result=calc.calculate(data)
    except calc.ReviewNeeded as exc:
        result=dict(status="REVIEW_REQUIRED",message=str(exc),rules=calc.rules())
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from None
    return JSONResponse(result,headers=HEADERS)


@router.get("/work-allowance-calculator",include_in_schema=False)
def page():
    return FileResponse(HERE/"work_allowance.html",headers=HEADERS|{"Content-Security-Policy":"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; form-action 'none'; base-uri 'none'; object-src 'none'"})


@router.get("/work-allowance-calculator.js",include_in_schema=False)
def script():
    return FileResponse(HERE/"work_allowance.js",media_type="text/javascript",headers=HEADERS)


@router.get("/work-allowance-calculator.css",include_in_schema=False)
def styles():
    return FileResponse(HERE/"work_allowance.css",media_type="text/css",headers=HEADERS)
