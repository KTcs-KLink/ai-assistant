"""Public form sources and field layouts for the local K:LINK workflows."""

from hashlib import sha256
import json
from pathlib import Path

from fastapi import HTTPException

from . import hr_data_policy


DATA = Path(__file__).with_name('data') / 'public_forms'
CATALOG = json.loads((DATA / 'catalog.json').read_text(encoding='utf-8'))
REVISION = CATALOG['revision']
FILE_ROUTE = '/api/benefits/hr/work/public-forms/'
# Publisher downloads matched against the preserved files in this catalogue revision.
PUBLISHER_DOWNLOAD_REVISION = 'public-forms-20261127-v3'
PUBLISHER_DOWNLOADS = frozenset({
    'agri_leave_application', 'alaska_personnel_action', 'appointment_notice',
    'candidate_application', 'candidate_scoring', 'condolence_application',
    'dankook_trip_report', 'expense_resolution', 'gist_minutes',
    'handover', 'incheon_appointment_notice', 'incheon_appointment_register',
    'income_example', 'insurance_acquisition', 'insurance_loss',
    'meeting_result', 'overtime_application', 'overtime_confirmation',
    'personnel_record_card', 'personnel_record_change', 'public_leave_application',
    'seed_hr_forms', 'tamucc_overtime_pay', 'tax_deduction',
    'training_application', 'withholding_statement', 'year_end_checklist_2025',
})
# Each tuple selects the retained PDF, zero-based page, and optional page half.
FILLABLE_CHAT_PAGES = {
    'leave_request': ('public_leave_application', 0, None),
    'leave_of_absence': ('seed_hr_forms', 27, 'right'),
    'resignation': ('seed_hr_forms', 28, 'left'),
    'return_to_work': ('seed_hr_forms', 28, 'right'),
    'handover': ('handover', 0, None),
    'profile_change': ('personnel_record_change', 0, None),
    'access_change': ('system_access', 0, None),
    'work_report': ('kocca_internal_report', 0, None),
    'trip_report': ('public_trip_report', 0, None),
    'exit_checklist': ('exit_clearance', 0, None),
    'attendance_fix': ('attendance_correction', 0, None),
    'employment_cert': ('employee_certificate_request', 0, None),
    'career_cert': ('employee_certificate_request', 0, None),
}
ORIGINAL_FILLED_CHAT = frozenset(FILLABLE_CHAT_PAGES)
CHAT_PDF_CELLS = {'candidate_files', 'evaluation', 'insurance', 'trip_expense', 'training_request', 'income_cert'}
LIBRARY_PDF_CELLS = {'expense', 'purchase', 'travel_expense', 'certificate_request', 'cooperation'}
NATIVE_CHAT_HWP = {'candidate_review','entry_form','tax_check'}
HWP_REPORTS = {'minutes', 'meeting_report'}
FILE_TITLES = {
    'handover': '업무인계·인수서 PDF', 'seed_hr_forms': '국립종자원 서식 원본 PDF',
    'insurance_acquisition': '자격취득 신고서 PDF', 'insurance_loss': '자격상실 신고서 PDF',
    'tax_deduction': '공제신고서 PDF', 'withholding_statement': '원천징수영수증 PDF',
    'expense_resolution': '일반 지출결의서 PDF', 'kepco_personnel_guidelines': '한전 인사관리지침 HWP',
    'training_application': '교육훈련 신청서식 XLSX', 'condolence_application': '경조사비 신청서 HWP',
    'agri_leave_application': '별지 11 휴가신청서 HWP',
    'public_leave_application': '별지 제9호 휴가신청서 PDF',
    'personnel_record_change': '별지 제3호의1 인사기록 변경신청서 원본 PDF',
    'appointment_notice': '별지 제8호 인사발령통지서 원본 PDF',
    'incheon_appointment_notice': '인천시설공단 인사발령통지서 원본 HWP',
    'incheon_appointment_register': '인천시설공단 발령대장 원본 HWP',
    'candidate_application': '미추홀구 직원복지회 응시원서 등 제출서류 원본 HWP',
    'candidate_scoring': '미추홀구 직원복지회 서류전형 배점기준·심사표 원본 HWP',
    'dankook_trip_report': '단국대학교 출장복명서 원본 HWP',
    'gist_minutes': '광주과학기술원 회의록 원본 HWP',
    'meeting_result': '한신대학교 회의결과보고서 원본 HWP',
    'personnel_record_card': '보건복지부 공무직·기간제 인사기록카드 원본 HWP',
    'overtime_application': '병무청 초과근무 신청서 원본 PDF',
    'overtime_confirmation': '병무청 초과근무 확인서 원본 PDF',
}


def public_form(workspace, template, values=None):
    record = CATALOG[workspace].get(template)
    if record is None:
        return None
    retained_key = record.get('original')
    if workspace == 'chat' and template == 'insurance':
        event = str((values or {}).get('event', ''))
        acquire, lose = '취득' in event, '상실' in event
        if acquire != lose:
            retained_key = 'insurance_acquisition' if acquire else 'insurance_loss'
    if workspace == 'chat' and template == 'training_request' and (values or {}).get('program'):
        from .hr_native_forms import training_row
        try:
            if training_row(values['program'], values.get('day')) is None:
                retained_key = 'training_open_course'
        except HTTPException as error:
            if not hr_data_policy.team_public_demo() or error.status_code != 503:
                raise
    if workspace == 'chat' and template == 'tax_check' and (values or {}).get('year') not in (None, '', '2025'):
        retained_key = None
    if workspace == 'chat' and template == 'allowance_request' and (values or {}).get('work_kind') not in (None, '', '연장', '초과'):
        retained_key = None
    if workspace == 'chat' and template == 'income_cert' and values:
        if '원천징수' not in values.get('certificate_kind', ''):
            retained_key = None
    program = (values or {}).get('program')
    if template == 'benefit_request':
        if program == '주택자금 대부':
            retained_key = 'bohun_housing_loan'
        elif program:
            return None
    original_link = None
    local = []
    publisher_downloads = []
    for key in record['files']:
        try:
            public_file(key)
        except HTTPException:
            if source := publisher_download(key):
                asset = CATALOG['files'][key]
                publisher_downloads.append(dict(title=(asset.get('title') or FILE_TITLES[key]) + ' · 게시처에서 내려받기',
                                                href=source,origin='publisher',sha256=asset['sha256']))
            continue
        asset = CATALOG['files'][key]
        link = dict(title=asset.get('title') or FILE_TITLES[key], href=FILE_ROUTE+key,
                    origin='retained_file', sha256=asset['sha256'])
        local.append(link)
        if key == retained_key:
            original_link = link
    original = FILLABLE_CHAT_PAGES.get(template) if workspace == 'chat' else None
    available = {link['href'] for link in local}
    if original and FILE_ROUTE+original[0] in available:
        status = 'fillable_original'
    elif original_link and workspace == 'chat' and retained_key == 'training_application':
        status = 'fillable_xlsx'
    elif original_link and ((workspace == 'chat' and template in CHAT_PDF_CELLS)
                            or (workspace == 'library' and template in LIBRARY_PDF_CELLS)):
        status = 'fillable_original'
    elif original_link and ((workspace == 'chat' and template in HWP_REPORTS | NATIVE_CHAT_HWP)
                            or (workspace == 'library' and template in {'weekly','condolence'})):
        from importlib.util import find_spec
        status = 'fillable_hwp' if find_spec('hwpkit') else 'retained_original'
    elif publisher_downloads and not original_link:
        status = 'reference_link'
    elif original or retained_key and not original_link:
        status = 'unavailable'
    elif original_link:
        status = 'retained_original'
    elif template == 'benefit_request' and not program and local:
        status = 'conditional_original'
    elif len(local) != len(record['files']):
        status = 'unavailable'
    elif local:
        status = 'retained_reference'
    else:
        status = 'reference_link' if record['links'] else 'unavailable'
    linked_urls = {download['href'] for download in publisher_downloads}
    return {
        'kind': record['kind'], 'title': record['title'], 'note': record['note'],
        'asset_status': status, 'original': original_link,
        'links': publisher_downloads + [
            dict(link, origin='publisher') for link in record['links']
            if link['href'] not in linked_urls
        ] + local,
    }


def section_labels(workspace, template):
    if template == 'benefit_request':
        return {}
    record = CATALOG[workspace].get(template, {})
    labels = {key: section for section, keys in record.get('sections', {}).items() for key in keys}
    if workspace == 'chat' and template == 'leave_request':
        # Supplemental usage fields belong to K:LINK's application, not the retained original.
        labels.update(leave_unit='사용 구분 및 시간', leave_minutes='사용 구분 및 시간')
    return labels


def publisher_download(key):
    if hr_data_policy.team_public_demo() and REVISION == PUBLISHER_DOWNLOAD_REVISION and key in PUBLISHER_DOWNLOADS:
        return CATALOG['files'][key]['source']
    return None


def public_file(key):
    record = CATALOG['files'].get(key)
    if record is None:
        raise HTTPException(404, '공개 원본을 찾지 못했어요.')
    path = DATA / record['filename']
    try:
        content = path.read_bytes()
    except OSError:
        raise HTTPException(503, '공개 원본 파일을 확인하지 못했어요.') from None
    if sha256(content).hexdigest() != record['sha256']:
        raise HTTPException(503, '공개 원본의 버전을 확인하지 못했어요.')
    return path, content
