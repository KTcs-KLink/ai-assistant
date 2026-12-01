"""Fill verified public PDF pages and append complete application details."""

import io

from fastapi import HTTPException
from pypdf import PdfReader, PdfWriter

from server.hr_appointment_ops import ASSIGNMENT_KEYS, ASSIGNMENT_LABELS
from server.hr_public_forms import FILLABLE_CHAT_PAGES, public_file
from .business_pdf import PublicFormOverlay, fit


def render(key, values, employee, annex, *, caption='K:LINK 로컬 시연 · 공개 원본에 기입 · 별첨 작성 내역 포함'):
    source, index, half = FILLABLE_CHAT_PAGES[key]
    _, data = public_file(source)
    writer = PdfWriter()
    page = writer.add_page(PdfReader(io.BytesIO(data)).pages[index])
    overlay = PublicFormOverlay(page)
    offset = float(page.mediabox.width) / 2 if half == 'right' else 0

    def put(bounds, text, size=9):
        x0, y0, x1, y1 = bounds
        region = (x0+offset, y0, x1+offset, y1)
        try:
            fit(overlay, region, text, size)
        except HTTPException as error:
            if error.status_code != 422:
                raise
            fit(overlay, region, '별첨 작성 내역 참조', 7)

    def replace_dates(bounds, start, end=None):
        if not start or end == '':
            return
        x0, y0, x1, y1 = bounds
        overlay.hide_hint((x0+offset, y0, x1+offset, y1))
        put(bounds, start if end is None else f'{start} ~ {end}')

    put((46, 18, 365, 33), caption, 8)
    if key == 'leave_request':
        put((169, 132, 524, 153), employee['name'])
        put((169, 164, 524, 186), employee['department'])
        if kind := values.get('leave_kind'):
            checkbox_x = {'연차': 166, '연차휴가': 166, '병가': 240, '생리휴가': 295, '특별휴가': 372}.get(kind, 448)
            y = overlay.height - 241
            check = overlay.canvas.beginPath()
            check.moveTo(checkbox_x, y)
            check.lineTo(checkbox_x + 2, y - 2)
            check.lineTo(checkbox_x + 6, y + 4)
            overlay.canvas.drawPath(check)
        minutes = (values.get('leave_minutes', '')+'분'
                   if values.get('leave_unit', '').replace(' ', '') == '시간연차' and values.get('leave_minutes') else '')
        reason=' · '.join(value for value in (values.get('leave_unit'),minutes,values.get('reason')) if value)
        put((169, 271, 523, 437), reason)
        for field, label, top in (('start', '부터', 452), ('end', '까지', 471)):
            if day := values.get(field):
                replace_dates((215, top, 367, top + 16), f'{day} {label}')
    elif key=='resignation':
        put((114, 124, 362, 145), employee['department'])
        put((119, 166, 362, 190), employee['role'])
        put((114, 235, 362, 257), employee['name'])
    elif key in {'leave_of_absence', 'return_to_work'}:
        absence = key=='leave_of_absence'
        department_y, name_y = (113, 139) if absence else (100, 133)
        put((109, department_y, 207, department_y+16), employee['department'])
        put((272, department_y, 373, department_y+16), employee['role'])
        put((109, name_y, 207, name_y+16), employee['name'])
        if absence:
            replace_dates((110, 191, 373, 208), values.get('start'), values.get('end',''))
            reason = ' · '.join(value for value in (values.get('leave_kind'),values.get('reason')) if value)
            put((110, 217, 373, 249), reason)
        else:
            put((110, 197, 373, 219), values.get('day'))
            put((110, 228, 373, 253), values.get('reason'))
    elif key=='handover':
        put((81, 225, 493, 262), values.get('detail'))
        put((81, 280, 493, 337), values.get('location'))
        replace_dates((373, 524, 506, 541), values.get('day'))
        put((302, 573, 413, 592), values.get('recipient'))

    elif key == 'access_change':
        put((166, 140, 521, 165), employee['department'])
        put((166, 184, 302, 204), employee['name'])
        put((420, 184, 520, 204), employee['role'])
        put((166, 280, 519, 342), ' · '.join(filter(None, (values.get('system'), values.get('permission')))))
        put((166, 396, 519, 453), values.get('reason'))
    elif key == 'trip_report':
        put((173, 257, 521, 279), values.get('purpose'))
        put((94, 350, 143, 378), employee['name'])
        put((147, 517, 517, 540), values.get('destination'))
        put((82, 580, 150, 657), ' ~ '.join(filter(None, (values.get('start'), values.get('end')))))
        put((166, 580, 518, 657), values.get('detail'))
    elif key == 'exit_checklist':
        put((128, 208, 200, 235), employee['department'])
        put((211, 208, 261, 235), employee['role'])
        put((282, 207, 330, 235), employee['name'])
        put((359, 208, 410, 235), values.get('day'))
    elif key == 'work_report':
        overlay.hide_hint((128, 256, 465, 281))
        put((158, 257, 515, 284), values.get('subject'), 12)
        overlay.hide_hint((90, 305, 520, 383))
        content = '\n'.join(filter(None, (values.get('transcript'), values.get('note'))))
        put((89, 309, 515, 585), content, 10)
        overlay.hide_hint((126, 608, 479, 635))
        put((139, 610, 487, 636), ' · '.join(filter(None, (employee['department'], employee['name']))), 10)
    elif key == 'profile_change':
        put((61, 142, 122, 213), '변경')
        put((203, 142, 279, 213), employee['role'])
        put((288, 142, 363, 213), employee['name'])
        detail = [f'{label}: {values[field]}' for label, field in
                  [('주소', 'address'), ('연락처', 'phone'), ('변경 사유', 'reason')] if values.get(field)]
        put((370, 142, 535, 216), '\n'.join(detail))
        put((282, 321, 516, 342), employee['department'])
        put((282, 389, 350, 405), employee['role'])
        put((378, 389, 461, 405), employee['name'])
    elif key == 'attendance_fix':
        put((147, 268, 284, 287), employee['department'])
        put((374, 268, 516, 287), employee['role'])
        put((147, 307, 515, 325), employee['name'])
        replace_dates((148, 345, 278, 362), values.get('day'))
        for field, top in [('check_in', 367), ('check_out', 389)]:
            if value := values.get(field):
                replace_dates((248, top, 328, top + 17), value)
        put((147, 420, 516, 455), values.get('reason'))
    elif key in {'employment_cert', 'career_cert'}:
        put((170, 172, 465, 190), employee['name'])
        put((238, 347, 516, 368), values.get('purpose'))
        left, top, right, bottom = (272, 662, 329, 677) if key == 'employment_cert' else (402, 643, 463, 658)
        overlay.canvas.ellipse(left, overlay.height-bottom, right, overlay.height-top)
    overlay.finish()
    if half:
        page.cropbox.lower_left = (offset, 0)
        page.cropbox.upper_right = (offset + float(page.mediabox.width) / 2, page.mediabox.height)
    writer.append(PdfReader(io.BytesIO(annex)))
    with io.BytesIO() as output:
        writer.write(output)
        return output.getvalue()


def render_appointment(plan):
    _, data = public_file('appointment_notice')
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    overlay = PublicFormOverlay(writer.pages[0])
    fit(overlay, (60, 31, 485, 50), 'K:LINK 로컬 시연 · 국가법령정보센터 공개 서식 기입본', 9)
    fit(overlay, (416, 141, 478, 157), plan['employee'])
    lines = [f'발령일: {plan["effective_on"]}',
             '시연 원장 반영 완료' if plan['state'] == 'applied' else '시연 원장 반영 예약']
    lines.extend(f'{label}: {plan["previous"][key]} → {plan["target"][key]}'
                 for key, label in zip(ASSIGNMENT_KEYS, ASSIGNMENT_LABELS))
    fit(overlay, (75, 175, 475, 258), '\n'.join(lines))
    overlay.finish()
    writer.add_metadata({'/Title': '인사발령통지서 · 공개 서식 시연 기입본'})
    with io.BytesIO() as output:
        writer.write(output)
        return output.getvalue()

