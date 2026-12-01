"""Exercise the employee appointment screen's owner-scoped API contracts."""

from io import BytesIO
from pypdf import PdfReader

from operations import automation
from server.tests.test_hr_appointment_operations import (
    ADMIN, APPROVAL, WORK, batch_decision, decide, operator, profile_request, send, upload,
)
from server.tests.test_hr_employee_work import client, confirm, demo, recruitment_operator, save



def test_employee_posting_tasks_downloads_and_inquiries_are_personal(client, recruitment_operator):
    automation.init()
    owner, other, guest = client('hr.a'), client('hr.b'), client('guest')
    admin = operator(recruitment_operator)
    preview = upload(admin, [
        ('DEMO-E001', '2026-12-17', '인재개발팀', '책임', '팀 업무 운영', '결재자 검토용 사유'),
    ]).raise_for_status().json()
    batch = send(admin, preview).raise_for_status().json()
    plan = batch_decision(admin, batch).raise_for_status().json()['items'][0]
    item_id = plan['id']
    board = WORK + '/appointments'
    path = board + '/' + item_id
    task = path + '/tasks/read_notice'
    token = 'a' * 32
    message = dict(submission=token, body='발령일 인수인계는 어떻게 준비하면 되나요?')

    for suffix in ('/document', '/calendar'):
        assert other.get(path + suffix).status_code == 404
        assert guest.get(path + suffix).status_code == 403
    assert other.put(task, json={'completed': True}).status_code == 404
    assert guest.put(task, json={'completed': True}).status_code == 403
    assert owner.put(path + '/tasks/access', json={'completed': True}).status_code == 422
    saved = owner.put(task, json={'completed': True}).raise_for_status().json()
    assert saved['tasks'][0]['completed_at']
    assert owner.put(task, json={'completed': True}).json() == saved
    entry = next(row for row in client('hr.a').get(board).json()['mine'] if row['id'] == item_id)
    assert entry['employee_tasks'] == saved['tasks']
    assert owner.put(task, json={'completed': False}).json()['tasks'][0]['completed_at'] is None

    letter = owner.get(path + '/document').raise_for_status()
    assert 'attachment' in letter.headers['Content-Disposition'] and letter.headers['Cache-Control'] == 'no-store'
    assert letter.headers['Content-Type'] == 'application/pdf'
    extracted = PdfReader(BytesIO(letter.content)).pages[0].extract_text()
    assert all(text in extracted for text in ('공개 서식 기입본', '시연 원장 반영 예약', '2026-12-17', '인재개발팀'))
    assert '결재자 검토용 사유' not in extracted
    calendar = owner.get(path + '/calendar').raise_for_status()
    assert calendar.headers['Content-Type'].startswith('text/calendar')
    assert calendar.content.count(b'BEGIN:VEVENT') == 1
    assert b'DTSTART;VALUE=DATE:20261217\r\nDTEND;VALUE=DATE:20261218\r\n' in calendar.content
    assert 'DEMO-E001' not in calendar.text and '인재개발팀' not in calendar.text
    paired = owner.get(path + '/calendar?handover_on=2026-12-16').raise_for_status().content
    assert paired.count(b'BEGIN:VEVENT') == 2 and b'DTSTART;VALUE=DATE:20261216\r\n' in paired
    assert paired.endswith(b'END:VCALENDAR\r\n') and all(len(line) <= 75 for line in paired.split(b'\r\n'))
    assert owner.get(path + '/calendar?handover_on=2026-02-30').status_code == 422

    assert other.post(path + '/inquiries', json=message).status_code == 404
    assert guest.post(path + '/inquiries', json=message).status_code == 403
    assert owner.post(path + '/inquiries', json=dict(message, body='연락처는 010-1234-5678입니다.')).status_code == 422
    receipt = owner.post(path + '/inquiries', json=message).raise_for_status().json()
    assert receipt['state'] == 'received' and receipt['item'] == item_id and receipt['team'] == '인사 운영'
    assert owner.post(path + '/inquiries', json=message).json()['id'] == receipt['id']
    assert owner.post(path + '/inquiries', json=dict(message, body='다른 내용으로 문의합니다.')).status_code == 409
    assert all(row['id'] != receipt['id'] for row in other.get(board + '/inquiries').json()['items'])
    case_path = '/api/control/admin/cases'
    linked = next(row for row in admin.get(case_path).raise_for_status().json()['items'] if row['id'] == receipt['id'])
    assert linked['appointment_id'] == item_id and linked['appointment_applicant'] == 'hr.a'
    reply = '소속 부서 담당자에게 인수인계 일정을 확인해 주세요.'
    assert admin.patch(case_path + '/' + linked['id'], json={
        'state': 'resolved', 'reply': reply, 'revision': linked['revision'],
    }).status_code == 200
    refreshed = next(row for row in client('hr.a').get(board + '/inquiries').json()['items'] if row['id'] == receipt['id'])
    assert (refreshed['state'], refreshed['reply']) == ('resolved', reply)

    assert admin.post(ADMIN + '/items/' + item_id + '/cancel', json={'confirmed': True}).status_code == 200
    assert owner.get(path + '/document').status_code == 409
    assert owner.get(path + '/calendar').status_code == 409
    assert owner.put(task, json={'completed': True}).status_code == 409


def test_employee_reads_return_reason_and_resubmits_the_same_profile_form(client, recruitment_operator):
    owner, other = client('hr.a'), client('hr.b')
    admin = operator(recruitment_operator)
    drafted = profile_request(owner, '시연시 직원화면로 23')['item']
    sent = confirm(owner, drafted).raise_for_status().json()
    path = WORK + '/items/' + sent['id']
    approval = APPROVAL + '/' + sent['id']
    note = '주소의 변경 사유를 구체적으로 적어 주세요.'
    payload = dict(confirmed=True, decision='returned', revision=sent['revision'], return_fields=['reason'])
    assert admin.post(approval, json=dict(payload, return_note='  ')).status_code == 422
    assert admin.post(approval, json=dict(payload, return_note='010-1234-5678 확인 요청')).status_code == 422
    returned = admin.post(approval, json=dict(payload, return_note=note)).raise_for_status().json()
    expected_feedback = returned['return_feedback']
    assert expected_feedback['note'] == note and expected_feedback['fields'] == [{'key': 'reason', 'label': '신청 사유'}]
    board = WORK + '/appointments'
    listing = owner.get(board).raise_for_status().json()['profile_changes']
    item = next(row for row in listing if row['id'] == sent['id'])
    assert item['return_feedback'] == expected_feedback and 'values' not in item
    assert other.get(path + '/draft').status_code == 404
    assert all(row['id'] != sent['id'] for row in other.get(board).json()['profile_changes'])
    draft = owner.get(path + '/draft').raise_for_status().json()
    assert draft['return_feedback'] == expected_feedback and draft['id'] == sent['id']
    values = {field['key']: field['value'] for field in draft['fields']}
    updated = save(owner, draft, dict(values, reason='시연 이사 후 우편물 주소 변경'))['item']
    assert updated['return_feedback'] == expected_feedback
    resent = confirm(owner, updated).raise_for_status().json()
    assert resent['id'] == sent['id'] and 'return_feedback' not in resent
    assert decide(admin, resent).raise_for_status().json()['status'] == 'approved'
    result = owner.get(path).raise_for_status().json()['profile_change']
    assert result['state'] == 'verified' and result['changes'][0]['matches_now']
