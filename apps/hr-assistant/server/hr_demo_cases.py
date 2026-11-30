"""Additional local calculation examples for the same synthetic employee."""
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import re
from typing import Literal


@dataclass(frozen=True)
class WorkExample:
    title: str
    day: date
    missing: Literal['night', 'wage']

    @property
    def question(self):
        day = self.day
        return f'{day.year}년 {day.month}월 {day.day}일 근무수당 계산해줘'


EXAMPLES = (
    WorkExample('야간근무시간 누락', date(2026, 9, 11), 'night'),
    WorkExample('통상임금 미확인', date(2026, 8, 14), 'wage'),
)
EXAMPLE_COMMAND = re.compile(
    r'(?:수당\s*계산\s*)?(야간\s*근무\s*시간\s*누락|통상\s*임금\s*미확인)\s*'
    r'(?:시연|예시|예제)(?:\s*(?:해|보여|실행해)\s*(?:줘|주세요|봐))?[.!?？~]*'
)
ORDINARY_DAY = date(2026, 11, 2)
OVERTIME_DAY = date(2026, 11, 13)


def available_to(identity):
    return identity['username'] == 'hr.a' and identity['scenario'] == 'complete'


def catalog(identity):
    return [dict(title=example.title, question=example.question) for example in EXAMPLES] if available_to(identity) else []


def selected_example(question):
    match = EXAMPLE_COMMAND.fullmatch(question)
    if not match:
        return None
    title = re.sub(r'\s+', '', match[1])
    return next(example for example in EXAMPLES if example.title.replace(' ', '') == title)


def move_record(row, target, *timestamps):
    offset = target - date.fromisoformat(row['worked_on'])
    return {**row, 'worked_on': target.isoformat(), 'source_revision': 'local-demo-cases-v1',
            **{key: (datetime.fromisoformat(row[key]) + offset).isoformat() for key in timestamps}}


def snapshots(november):
    """Derive new A-only sample months from A's own fictional work and wage rows."""
    schedules = {row['worked_on']: row for row in november['work_schedules']}
    attendance = {row['worked_on']: row for row in november['attendance_records']}
    for example in EXAMPLES:
        period = example.day.strftime('%Y-%m')
        last_day = monthrange(example.day.year, example.day.month)[1]
        verified = example.missing != 'wage'
        payroll = {**november['payroll_periods'][0], 'period': period,
                   'status': 'basis_verified' if verified else 'draft',
                   'ordinary_wage_confirmed': verified, 'items_complete': verified,
                   'source_revision': 'local-demo-cases-v1'}
        items = [{**row, 'period': period, 'source_revision': 'local-demo-cases-v1'}
                 for row in november['payroll_items']]
        if not verified:
            next(row for row in items if row['item_code'] == 'POSITION')['ordinary_wage_included'] = None
        label = f'시연 직원 A · {example.title} 예시'
        scope = {
            'employees': [{**november['employees'][0], 'display_label': label}],
            'payroll_periods': [payroll], 'payroll_items': items,
            'attendance_periods': [{**november['attendance_periods'][0], 'period': period,
                                    'complete_through': example.day.replace(day=last_day).isoformat(),
                                    'source_revision': 'local-demo-cases-v1'}],
            'work_schedules': [], 'attendance_records': [], 'leave_ledger': november['leave_ledger'],
        }
        for number in range(1, last_day + 1):
            day = example.day.replace(day=number)
            if day.weekday() >= 5:
                continue
            template = (OVERTIME_DAY if day == example.day else ORDINARY_DAY).isoformat()
            scope['work_schedules'].append(move_record(schedules[template], day, 'planned_start', 'planned_end'))
            record = move_record(attendance[template], day, 'check_in_at', 'check_out_at')
            if day == example.day and example.missing == 'night':
                record['night_minutes'] = None
            scope['attendance_records'].append(record)
        yield period, scope
