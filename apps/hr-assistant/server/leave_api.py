"""Public, stateless manual-entry calculator; no employee records or sessions."""
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

try:
    from . import leave_calculator as calc
    from . import calculation_rules
except ImportError:
    import leave_calculator as calc
    import calculation_rules

router = APIRouter(tags=["leave-calculator"])
HERE = Path(__file__).resolve().parent
HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"}


def checked_rule_source(source_id):
    try:source=calculation_rules.load()['sources'].get(source_id)
    except calculation_rules.RulesUnavailable as exc:raise HTTPException(503,str(exc)) from None
    if not source:raise HTTPException(404,'계산에 연결된 근거가 아닙니다.')
    return source


@router.get('/api/calculators/rule-sources/{source_id}')
def rule_source(source_id:str):
    return JSONResponse(calculation_rules.public_source(checked_rule_source(source_id)),headers=HEADERS)


@router.get('/api/calculators/rule-sources/{source_id}/original')
def rule_original(source_id:str):
    source=checked_rule_source(source_id)
    path=calculation_rules.checked_path(source['snapshot_relative_path'],calculation_rules.PACKAGE)
    if path.suffix!='.pdf':raise HTTPException(404,'이 근거는 본문으로 확인해 주세요.')
    return FileResponse(path,media_type='application/pdf',headers=HEADERS|{'Content-Disposition':'inline'})


@router.get("/api/calculators/leave/rules")
def get_rules():
    return JSONResponse(calc.rules(), headers=HEADERS)


@router.post("/api/calculators/leave")
def calculate(data: calc.LeaveInput, request: Request):
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "허용되지 않은 계산 요청입니다.")
    try:
        result = calc.calculate(data)
    except calc.ReviewNeeded as exc:
        result = dict(status="REVIEW_REQUIRED", message=str(exc), rules=calc.rules())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return JSONResponse(result, headers=HEADERS)


@router.get("/leave-calculator", include_in_schema=False)
def calculator_page():
    return FileResponse(HERE / "leave_calculator.html", headers=HEADERS | {
        "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; form-action 'none'; base-uri 'none'; object-src 'none'"})


@router.get("/leave-calculator.js", include_in_schema=False)
def calculator_script():
    return FileResponse(HERE / "leave_calculator.js", media_type="text/javascript", headers=HEADERS)


@router.get("/leave-calculator.css", include_in_schema=False)
def calculator_styles():
    return FileResponse(HERE / "leave_calculator.css", media_type="text/css", headers=HEADERS)
