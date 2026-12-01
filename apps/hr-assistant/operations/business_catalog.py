"""K:LINK field definitions authored from statutory forms and business rules."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path

from fastapi import HTTPException
from server.hr_public_forms import public_form, section_labels
from .business_forms import LIBRARY_REVISION, expanded_templates
from .business_tables import canonical_items

DATA = Path(__file__).with_name("business_data")
REVISION = "klink-business-20261122-v1"
ACTORS = {
    "writer": dict(id="writer", name="김가상", title="작성 직원", department="인사팀", role="employee"),
    "colleague": dict(id="colleague", name="이가상", title="동료 직원", department="인사팀", role="employee"),
    "lead": dict(id="lead", name="박가상", title="팀장", department="인사팀", role="approver"),
    "hr": dict(id="hr", name="최가상", title="인사 담당", department="인사팀", role="approver"),
    "observer": dict(id="observer", name="정가상", title="참조 직원", department="경영지원팀", role="observer"),
}

ACCOUNT_ROLES = {'hr.a': ('writer', 'lead', 'hr'), 'hr.b': ('colleague',), 'hr.c': ('observer',)}


def field(key, label, kind="text", required=True, limit=120, options=None, section="기본 정보"):
    return dict(key=key, label=label, type=kind, required=required, max_length=limit, options=options or [], section=section)


TEMPLATES = {
    "weekly": dict(id="weekly", title="주간 업무보고", category="업무보고", provenance="KLINK_ORIGINAL_MOCK",
        description="금주 실적·다음 주 계획·이슈를 정리하는 K:LINK 자체 시연 양식", fields=[
            field("department", "작성 부서"), field("person", "작성자"),
            field("start", "보고 시작일", "date"), field("end", "보고 종료일", "date"),
            field("performance", "금주 업무실적", "textarea", limit=1800, section="업무 내용"),
            field("plan", "다음 주 업무계획", "textarea", limit=1800, section="업무 내용"),
            field("risks", "미결·이슈 및 대응", "textarea", False, 1000, section="업무 내용"),
            field("help", "협조·건의사항", "textarea", False, 800, section="업무 내용")]),
    "travel": dict(id="travel", title="출장신청서", category="전자결재", provenance="PUBLIC_STATUTORY_FORM",
        description="국가공무원 복무규칙 별지 제3호서식 · 원본 표에 출장자 1명의 내용을 기입", fields=[
            field("grade", "직급", limit=12), field("person", "성명", limit=12),
            field("purpose", "출장목적", "textarea", limit=90),
            field("start", "출장 시작일", "date"), field("end", "출장 종료일", "date"),
            field("destination", "출장지", limit=32), field("transfer", "이동사항", required=False, limit=100),
            field("cost", "여비(원)", "number", False, 12)]),
    "attendance": dict(id="attendance", title="근무상황부 · 휴가/근태", category="전자결재", provenance="PUBLIC_STATUTORY_FORM",
        description="국가공무원 복무규칙 별지 제1호서식 · 신청 1건을 첫 행에 기입", fields=[
            field("department", "부서", limit=18), field("grade", "직급", limit=12), field("person", "성명", limit=12),
            field("kind", "종별", "select", options=["연가", "병가", "공가", "특별휴가", "특별휴가(육아시간)", "지각", "조퇴", "외출", "출장", "결근"]),
            field("start", "시작 일시", "datetime-local"), field("end", "종료 일시", "datetime-local"),
            field("duration", "일수·시간", limit=16),
            field("reason", "사유(원본 비고에 따라 일부 종별은 기재하지 않음)", "textarea", False, 60),
            field("contact", "연락처(시연 내선)", required=False, limit=22)]),
    "duty": dict(id="duty", title="당직근무 일지", category="업무보고", provenance="PUBLIC_STATUTORY_FORM",
        description="국가공무원 복무규칙 별지 제6호서식 · 앞·뒷면을 모두 보존", fields=[
            field("duty_date", "당직일", "date"), field("duty_type", "당직 구분", "select", options=["일직", "숙직"]),
            field("duty_name", "당직명", limit=18), field("department", "소속", limit=18),
            field("grade", "직위(직급)", limit=12), field("person", "성명", limit=12),
            field("instructions", "지시받은 사항", "textarea", False, 100, section="처리·보고"),
            field("action", "조치사항", "textarea", False, 120, section="처리·보고"),
            field("issued", "지시한 사항", "textarea", False, 100, section="처리·보고"),
            field("outcome", "조치결과 확인", "textarea", False, 120, section="처리·보고"),
            field("reports", "보고사항", "textarea", limit=100, section="처리·보고"),
            field("handover_items", "인계사항 · 물품", "textarea", False, 45, section="처리·보고"),
            field("handover_documents", "인계사항 · 문서", "textarea", False, 45, section="처리·보고"),
            field("handover_other", "인계사항 · 기타", "textarea", False, 45, section="처리·보고"),
            field("doc_kind", "문서 종류", required=False, limit=12, section="문서처리"),
            field("doc_no", "발송 문서번호", required=False, limit=15, section="문서처리"),
            field("recipient", "발송 수신처", required=False, limit=24, section="문서처리"),
            field("doc_title", "발송 제목", required=False, limit=24, section="문서처리"),
            field("received", "접수", required=False, limit=12, section="문서처리"),
            field("transferred", "인계", required=False, limit=12, section="문서처리"),
            field("doc_note", "문서 비고", required=False, limit=20, section="문서처리"),
            field("overtime_dept", "특근 소속·부서", required=False, limit=25, section="특근자"),
            field("overtime_workers", "특근 근무자", required=False, limit=25, section="특근자"),
            field("overtime_hours", "특근시간", required=False, limit=20, section="특근자"),
            field("patrol_from", "순찰 시작", "time", False, section="순찰·연락(뒷면)"),
            field("patrol_to", "순찰 종료", "time", False, section="순찰·연락(뒷면)"),
            field("patrol_note", "발견사실 및 처리개요", "textarea", False, 180, section="순찰·연락(뒷면)"),
            field("patrol_person", "순찰자", required=False, limit=15, section="순찰·연락(뒷면)"),
            field("contact_summary", "연락사항", required=False, limit=25, section="순찰·연락(뒷면)"),
            field("contact_org", "연락기관", required=False, limit=25, section="순찰·연락(뒷면)"),
            field("receiver_position", "수화자 소속·직위", required=False, limit=25, section="순찰·연락(뒷면)"),
            field("receiver", "수화자 성명", required=False, limit=12, section="순찰·연락(뒷면)"),
            field("sender", "송화자 성명", required=False, limit=12, section="순찰·연락(뒷면)"),
            field("anomaly", "이상 유무", required=False, limit=30, section="순찰·연락(뒷면)"),
            field("back_note", "연락 비고", required=False, limit=100, section="순찰·연락(뒷면)")]),
}


ADDED_TEMPLATES=expanded_templates(field)
TEMPLATES.update(ADDED_TEMPLATES)
PUBLIC_LIBRARY_PDFS = {
    'expense': 'expense_resolution', 'purchase': 'purchase_requisition',
    'travel_expense': 'domestic_travel_expense', 'certificate_request': 'employee_certificate_request',
    'cooperation': 'cooperation_letter',
    'career_break': 'seed_hr_forms',
    'leave': 'public_leave_application',
    'overtime': 'overtime_application',
    'proposal': 'kocca_internal_report',
    'business_report': 'kocca_internal_report',
}


def template(key):
    if key not in TEMPLATES: raise HTTPException(422, "지원하는 양식을 선택해 주세요.")
    return TEMPLATES[key]


def form_fields(key):
    fields = template(key)['fields']
    sections = section_labels('library', key)
    if not sections:
        return fields
    by_key = {field['key']: field for field in fields}
    return [dict(by_key[field], section=section) for field, section in sections.items()]


def _verified_file(record):
    path = DATA/record['path']
    return path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == record['sha256']


def catalog_entry(key):
    entry = template(key)
    candidate = public_form('library', key)
    metadata = source(key, verify=False)
    files = {kind: record for kind, record in metadata['files'].items() if _verified_file(record)}
    return {**entry, 'fields': form_fields(key), 'source': {**metadata, 'files': files}, 'public_form': candidate,
            'public_form_pdf': can_fill_original(key),
            'description': candidate['title'] if candidate and candidate['kind'] == 'adapted' else entry['description']}


def can_fill_original(key):
    return template(key)['provenance'] == 'PUBLIC_STATUTORY_FORM' or key in PUBLIC_LIBRARY_PDFS


def source(key, verify=True):
    template(key)
    if key == "weekly":
        return dict(provenance="KLINK_ORIGINAL_MOCK", title="K:LINK 자체 주간보고 시연 양식", files={},
                    publisher="K:LINK", company="K:LINK 시연", source_url=None, source_version=REVISION,
                    ktcs_approved=False, applicability="자체 설계한 시연 양식. 공개기관 원본이 아님.")
    if key in ADDED_TEMPLATES:
        result=dict(provenance='KLINK_ORIGINAL_MOCK',title=TEMPLATES[key]['title']+' · K:LINK 자체 양식',files={},
                    publisher='K:LINK',company='K:LINK 시연',source_url=None,source_version=LIBRARY_REVISION,
                    ktcs_approved=False,applicability='독자 구성한 시연 양식. 회사 지급 기준·서식 적용·최종 승인은 별도 확인 대상입니다.')
        if key=='expense':
            reference=json.loads((DATA/'expanded_sources.json').read_text(encoding='utf-8'))['references'][key]
            result.update(files=reference['files'],source_url=reference['source_url'],reference_only=True,
                          reference_title=reference['title'],reference_version=reference['source_version'],
                          applicability='K:LINK 자체 입력 양식. 첨부한 공공기관 원본은 참고용이며 원본 기입본·KTCS 공식 양식이 아닙니다.')
            if verify:
                for record in result['files'].values():
                    if not _verified_file(record):
                        raise HTTPException(503,'공개 참고 원본의 버전을 확인하지 못했습니다.')
        return result
    manifest = json.loads((DATA/"sources.json").read_text(encoding="utf-8"))
    item = next(row for row in manifest["forms"] if row["id"] == key)
    if verify:
        for row in item["files"].values():
            if not _verified_file(row):
                raise HTTPException(503, "공개 원본의 버전을 확인하지 못해 서식 생성을 보류했습니다.")
    return item


def validate_fields(key, values, complete=False):
    definition = template(key)
    allowed = {row["key"]:row for row in definition["fields"]}
    if set(values)-set(allowed): raise HTTPException(422, "양식에 없는 항목이 포함되어 있습니다.")
    clean = {}
    for name, row in allowed.items():
        value = values.get(name, "")
        if not isinstance(value, str): raise HTTPException(422, "입력값은 문자열이어야 합니다.")
        value = value.strip()
        if len(value)>row["max_length"] or any(ord(c)<32 and c not in "\n\t" for c in value):
            raise HTTPException(422, row["label"]+"의 길이와 내용을 확인해 주세요.")
        if re.search(r"\b\d{6}[- ]?[1-4]\d{6}\b|sk-[A-Za-z0-9_-]{12,}", value):
            raise HTTPException(422, "주민등록번호나 API 키는 시연 서식에 넣을 수 없습니다.")
        if complete and row["required"] and not value: raise HTTPException(422, row["label"]+"을 입력해 주세요.")
        if row['type']=='line_items':
            clean[name]=canonical_items(row,value,complete=complete)
            continue
        if value:
            try:
                if row["type"] == "date": date.fromisoformat(value)
                if row["type"] == "datetime-local":
                    from datetime import datetime
                    datetime.strptime(value, "%Y-%m-%dT%H:%M")
                if row["type"] == "time":
                    from datetime import datetime
                    datetime.strptime(value, "%H:%M")
                if row["type"] == "number" and (not value.isdigit() or int(value)>999999999999): raise ValueError()
                if row["type"] == "select" and value not in row["options"]: raise ValueError()
            except ValueError: raise HTTPException(422, row["label"]+"의 형식을 확인해 주세요.") from None
        clean[name] = value
    if clean.get("start") and clean.get("end") and clean["start"] > clean["end"]:
        raise HTTPException(422, "종료일은 시작일보다 빠를 수 없습니다.")
    if key == "attendance" and clean.get("kind") in {"연가", "지각", "조퇴", "외출", "특별휴가(육아시간)"} and clean.get("reason"):
        raise HTTPException(422, "공개 원본 비고 3에 따라 이 종별의 사유란은 비워 두세요.")
    if key == "attendance" and clean.get("duration") and not re.fullmatch(r"\d{1,3}(?:\.\d{1,2})?\s*(?:일|시간)", clean["duration"]):
        raise HTTPException(422, "일수·시간은 '1일' 또는 '2시간'처럼 입력해 주세요.")
    if key=='certificate_request' and clean.get('copies') and not 1<=int(clean['copies'])<=20:
        raise HTTPException(422,'발급 부수는 1~20부로 입력해 주세요.')
    if key=='overtime' and clean.get('requested_minutes') and not 1<=int(clean['requested_minutes'])<=1440:
        raise HTTPException(422,'신청 근무시간은 1~1440분으로 입력해 주세요.')
    if key in {'overtime','leave'} and clean.get('start') and clean.get('end') and clean['start']==clean['end']:
        raise HTTPException(422,'종료 시각은 시작 시각보다 늦어야 합니다.')
    if key=='overtime' and all(clean.get(name) for name in ['start','end','requested_minutes']):
        span=(datetime.strptime(clean['end'],'%Y-%m-%dT%H:%M')-datetime.strptime(clean['start'],'%Y-%m-%dT%H:%M')).total_seconds()/60
        if int(clean['requested_minutes'])>span:raise HTTPException(422,'신청 근무시간이 입력한 시작·종료 시각의 범위를 넘었습니다.')
    if key=='career_break' and clean.get('return_date') and clean.get('end') and clean['return_date']<clean['end']:
        raise HTTPException(422,'복직 예정일과 휴직 종료 예정일을 확인해 주세요.')
    return clean
