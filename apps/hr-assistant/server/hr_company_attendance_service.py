"""Scope checks and business operations above the company attendance connector."""
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import Field

from . import hr_company_attendance_provider as provider
from .hr_company_attendance_contracts import (
    AggregateReport, Application, Approval, Calendar, Contract, Key, Label,
    Ledger, LedgerSet, Submission,
)
from .hr_company_attendance_hours import close_items, measures, minutes, summarize
from .hr_company_attendance_schedule import PlanningBundle, draft_schedule


MIN_GROUP = 5
KST = ZoneInfo('Asia/Seoul')
APPLICATION_TOOLS = {
    'correction': 'submit_attendance_correction', 'remote': 'submit_remote_work_request',
    'flex': 'submit_flexible_work_request', 'trip': 'submit_business_trip_request',
}
LABELS = {'correction': '근태 정정', 'remote': '재택근무', 'flex': '유연근무', 'trip': '출장'}
STATUS = {'submitted': '결재 대기', 'approved': '승인', 'rejected': '반려', 'returned': '보완 요청',
          'applied': '원장 반영', 'saved_draft': '초안 저장'}


def today():
    return datetime.now(KST).date()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def audit(actor, operation, outcome, evidence=None):
    path = Path(os.getenv('KLINK_DATA_DIR', str(Path(__file__).parent / '.data'))) / 'attendance-company-audit.sqlite3'
    path.parent.mkdir(exist_ok=True, parents=True)
    actor_key = digest([actor.tenant_id, actor.subject]) if actor else 'anonymous'
    with closing(sqlite3.connect(path, timeout=8)) as conn, conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS attendance_audit (
            at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, actor TEXT NOT NULL, operation TEXT NOT NULL,
            outcome TEXT NOT NULL, receipt TEXT NOT NULL
        )''')
        conn.execute('INSERT INTO attendance_audit(actor,operation,outcome,receipt) VALUES (?,?,?,?)',
                     (actor_key, operation, outcome, digest(evidence) if evidence is not None else ''))


def clock(value):
    return value.strftime('%m-%d %H:%M') if value else '미확인'


def duration(amount):
    return f'{amount // 60}시간 {amount % 60:02d}분'


def table(title, columns, rows):
    return dict(title=title, columns=list(columns), rows=[[str(value) for value in row] for row in rows])


def answer(title, text, tables=(), sources=(), **extra):
    return dict(title=title, text=text, tables=list(tables), sources=list(sources), **extra)


def policy_basis(policy):
    return dict(title=f'{policy.title} {policy.article} · {policy.revision} · 승인 {policy.approved_ref}',
                url=policy.source_url)


def deny(text='이 근태 업무를 처리할 권한을 확인해 주세요.'):
    raise HTTPException(403, text)


class ApprovalRow(Contract):
    approval: Approval
    team_id: Key
    department_id: Key
    subject_label: Label
    application: Application | None = None


class ApprovalQueue(Contract):
    tenant_id: Key
    rows: list[ApprovalRow] = Field(max_length=100)


class AlertInbox(Contract):
    tenant_id: Key
    subject: Key
    events: list[tuple[date, Label, Label]] = Field(max_length=100)


class CompanyAttendance:
    def __init__(self, config, actor, token):
        self.config, self.actor, self.token = config, actor, token

    def require(self, grant, roles):
        if self.actor.role not in roles or grant not in self.actor.grants:
            deny()

    def call(self, name, model=None, **arguments):
        audit(self.actor, name, 'started', arguments)
        try:
            result = provider.rpc(self.config, self.token, name, arguments)
            if result.get('tenant_id') != self.actor.tenant_id:
                deny('회사 데이터 접근 범위를 확인해 주세요.')
            if model is not None:
                result = provider.validated(model, result)
        except HTTPException as error:
            audit(self.actor, name, f'http_{error.status_code}')
            raise
        audit(self.actor, name, 'completed', result.model_dump(mode='json') if model else result)
        return result

    def scoped(self, team, department):
        return (self.actor.role == 'manager' and team in self.actor.team_ids
                or self.actor.role == 'hr' and department in self.actor.department_ids)

    def ledgers(self, day, managed=False):
        self.require('attendance.read', {'manager', 'hr'} if managed else {'employee', 'manager', 'hr'})
        scope = {'kind': 'self', 'employee_id': self.actor.employee_id}
        if managed and self.actor.role == 'manager':
            scope = {'kind': 'teams', 'ids': self.actor.team_ids}
        elif managed:
            scope = {'kind': 'departments', 'ids': self.actor.department_ids}
        bundle = self.call('get_attendance_bundle', LedgerSet, as_at=str(day), scope=scope)
        seen = set()
        for ledger in bundle.ledgers:
            if (ledger.tenant_id != self.actor.tenant_id or ledger.employee_id in seen
                    or not ledger.policy.cycle_start <= day <= ledger.policy.cycle_end
                    or ledger.as_of > today()
                    or any(approval.employee_id != ledger.employee_id for approval in ledger.approvals)
                    or (managed and not self.scoped(ledger.team_id, ledger.department_id))
                    or (not managed and ledger.employee_id != self.actor.employee_id)):
                deny('요청 범위와 일치하는 회사 근태 기록을 확인해 주세요.')
            seen.add(ledger.employee_id)
        if not managed and len(bundle.ledgers) != 1:
            raise HTTPException(404, '해당 정산 기간의 본인 근태 원장을 확인하지 못했어요.')
        return bundle.ledgers

    def personal(self, day, operation, extra=None):
        ledger = self.ledgers(day)[0]
        rows = measures(ledger)
        summary = summarize(ledger, rows)
        sources = [policy_basis(ledger.policy)]
        if operation == 'close':
            actions = close_items(ledger, rows)
            close_table = table('내가 처리할 근태', ('날짜', '확인할 항목'),
                                ((day, ' · '.join(flags)) for day, flags in actions[:150]))
            text = f'{len(actions)}개 날짜를 확인해 주세요. 승인된 일정과 결재 상태를 원장과 대조했습니다.'
            followups = [f'{day} 근태 정정 신청서 작성해줘' for day, flags in actions
                         if any('누락' in flag or '보완' in flag or '지각' in flag or '조퇴' in flag for flag in flags)]
            return answer('근태 마감 도우미', text, [close_table] if actions else [], sources, followups=followups[:3])
        if operation == 'simulate':
            if extra is None:
                return answer('근무시간 가정 계산', '추가로 일할 시간을 시간 또는 분으로 입력해 주세요.', sources=sources)
            expected = summary['actual'] + extra
            difference = summary['limit_minutes'] - expected
            text = f'{duration(summary["actual"])} + {duration(extra)} = {duration(expected)}입니다.'
            text += (f' 설정 한도까지 {duration(difference)} 남습니다.' if difference >= 0
                     else f' 설정 한도를 {duration(-difference)} 넘습니다.')
            if summary['unknown_days']:
                text += f' 미확인 기록 {summary["unknown_days"]}일을 제외한 가정입니다.'
            return answer('근무시간 가정 계산', text, sources=sources)
        span = f'{ledger.policy.cycle_start} ~ {ledger.policy.cycle_end}'
        text = (f'{span} 정산 기간의 확인 시간은 {duration(summary["actual"])}입니다. '
                f'누적 경고 {summary["stage"]}단계, 설정 한도까지 {duration(summary["remaining_minutes"])}, '
                f'잔여 예정 근무일 {summary["remaining_workdays"]}일입니다.')
        if summary['unknown_days']:
            text += f' 확인이 필요한 날짜는 {summary["unknown_days"]}일입니다.'
        total = table('분류별 합계', ('실근로', '소정', '연장', '야간', '휴일'), [[duration(summary[key])
                       for key in ('actual', 'regular', 'overtime', 'night', 'holiday')]])
        detail = table('일별 원장 대조', ('날짜', '출근', '퇴근', '근무 형태', '실근로', '확인할 항목'),
                       ((day, clock(row.start), clock(row.end), LABELS.get(row.work_type, '출근' if row.work_type else '—'),
                         '미확인' if row.unknown else duration(row.actual), ' · '.join(row.flags) or '—')
                        for day, row in list(rows.items())[-31:]))
        return answer('회사 원장 근무시간', text + ' 출퇴근 간격에서 휴게를 차감합니다. 야간은 해당 시간대와 겹친 시간입니다.',
                      [total, detail], sources)

    def approvals(self, managed):
        roles = {'manager', 'hr'} if managed else {'employee', 'manager', 'hr'}
        self.require('attendance.review' if managed else 'attendance.read', roles)
        result = self.call('list_attendance_approvals', ApprovalQueue, mode='inbox' if managed else 'self')
        selected = {}
        for item in result.rows:
            approval = item.approval
            in_scope = (self.scoped(item.team_id, item.department_id) and approval.employee_id != self.actor.employee_id
                        if managed else approval.employee_id == self.actor.employee_id)
            if not in_scope or approval.id in selected:
                deny('결재의 담당자·소속 범위를 확인해 주세요.')
            if item.application and (item.application.kind, item.application.start, item.application.end) != (
                    approval.kind, approval.start, approval.end):
                raise HTTPException(502, '결재 원본의 신청 유형과 기간을 확인해 주세요.')
            selected[approval.id] = item
        return selected

    def report_snapshot(self, month):
        result = self.call('get_overtime_report', AggregateReport, month=month,
                           departments=self.actor.department_ids)
        if result.month != month or result.as_of > today():
            raise HTTPException(502, '부서 리포트의 기준월을 확인해 주세요.')
        groups = {group.department_id: group for group in result.groups}
        if len(groups) != len(result.groups) or not groups.keys() <= set(self.actor.department_ids):
            deny('부서 집계의 열람 범위를 확인해 주세요.')
        if any(group.month_end and (group.month_end.start.strftime('%Y-%m') != month
                or group.month_end.overtime_minutes > group.overtime_minutes) for group in groups.values()):
            raise HTTPException(502, '부서 리포트의 월말 구간을 확인해 주세요.')
        return result, {key: group for key, group in groups.items() if group.subject_count >= MIN_GROUP}

    def report(self, month, trend=False):
        self.require('attendance.read', {'hr', 'executive'})
        if trend:
            latest = date.fromisoformat(month + '-01')
            previous = (latest - timedelta(days=1)).replace(day=1)
            era = [(previous - timedelta(days=1)).strftime('%Y-%m'), previous.strftime('%Y-%m'), month]
            snapshots = [self.report_snapshot(period) for period in era]
            common = set.intersection(*(set(groups) for _, groups in snapshots))
            rows = [(result.month, snapshots[-1][1][key].label, duration(groups[key].overtime_minutes), groups[key].late_count)
                    for result, groups in snapshots for key in sorted(common)]
            return answer('부서 근태 추이', f'{era[0]}부터 {month}까지 매월 {MIN_GROUP}명 이상인 부서를 표시합니다.',
                          [table('부서별 월간 추이', ('기준월', '부서', '연장', '지각 확인'), rows)],
                          [dict(title=basis, url=None) for basis in dict.fromkeys(result.basis for result, _ in snapshots)])
        result, groups = self.report_snapshot(month)
        eligible = list(groups.values())
        rows = [(group.label, duration(group.regular_minutes), duration(group.overtime_minutes),
                 duration(group.night_minutes), duration(group.holiday_minutes), group.late_count, group.unknown_days)
                for group in eligible]
        summary = f'{month} 부서별 집계입니다. {MIN_GROUP}명 이상인 부서의 집계를 표시합니다.'
        patterns = [(group.label, '월화수목금토일'[item.weekday], item.late_count, duration(item.overtime_minutes))
                    for group in eligible for item in group.weekdays if item.subject_count >= MIN_GROUP]
        tables = [table('부서별 근태', ('부서', '소정', '연장', '야간', '휴일', '지각 확인', '미확인'), rows)]
        if patterns:
            tables.append(table('요일별 근태 패턴', ('부서', '요일', '지각 확인', '연장'), patterns))
        month_end = [(group.label, group.month_end.start, duration(group.month_end.overtime_minutes),
                      duration(group.overtime_minutes))
                     for group in eligible if group.month_end and group.month_end.subject_count >= MIN_GROUP]
        if month_end:
            tables.append(table('월말 초과근무', ('부서', '월말 시작일', '월말 연장', '월 전체 연장'), month_end))
        return answer('부서 근태 리포트', summary, tables,
                      [dict(title=result.basis, url=None)])

    def managed_summary(self, day, only_issues=False, warnings_only=False):
        ledgers = self.ledgers(day, managed=True)
        rows, count = [], 0
        for ledger in ledgers:
            results = measures(ledger)
            summary = summarize(ledger, results)
            items = close_items(ledger, results)
            count += sum(item.status == 'submitted' for item in ledger.approvals)
            if (only_issues and not items) or (warnings_only and not summary['stage']):
                continue
            rows.append((ledger.subject_label, duration(summary['actual']), summary['stage'],
                         summary['remaining_workdays'], ', '.join(str(day) for day, _ in items[:10]) or '—'))
        return answer('담당 범위 근태 마감', f'담당 범위의 대기 결재 {count}건과 확인할 근태를 표시합니다.',
                      [table('직원 근태 현황', ('직원', '확인 시간', '경고 단계', '잔여 근무일', '확인 날짜'), rows)],
                      list({ledger.policy.policy_id: policy_basis(ledger.policy) for ledger in ledgers}.values()))

    def alert_inbox(self):
        self.require('attendance.read', {'employee', 'manager', 'hr'})
        result = self.call('list_attendance_alerts', AlertInbox)
        if result.subject != self.actor.subject:
            deny()
        return answer('근태 알림', f'받은 알림 {len(result.events)}건입니다.',
                      [table('알림', ('날짜', '구분', '내용'), result.events)] if result.events else [])

    def preview_application(self, application: Application):
        self.require('attendance.submit', {'employee', 'manager', 'hr'})
        ledger = self.ledgers(application.start)[0]
        active = {'submitted', 'approved', 'applied'}
        if any(approval.kind == application.kind and approval.status in active and
               approval.start <= application.end and application.start <= approval.end for approval in ledger.approvals):
            raise HTTPException(409, '같은 기간에 결재 중이거나 승인된 신청이 있습니다.')
        basis = {'policy_revision': ledger.policy.revision, 'employee_id': ledger.employee_id,
                 'team_id': ledger.team_id}
        if application.kind == 'correction':
            if application.start > ledger.as_of:
                raise HTTPException(422, '이미 지난 근무 기록의 날짜를 입력해 주세요.')
            existing = [row for row in ledger.records if row.day == application.start and row.status != 'rejected']
            if len(existing) > 1:
                raise HTTPException(409, '정정할 기록이 여러 건입니다. 담당자에게 원장 확인을 요청해 주세요.')
            record = existing[0] if existing else None
            zone = ZoneInfo(ledger.policy.timezone)
            start = (datetime.combine(application.start, application.check_in, zone) if application.check_in
                     else record.start if record else None)
            end_day = application.check_out_day or application.start
            end = (datetime.combine(end_day, application.check_out, zone) if application.check_out
                   else record.end if record else None)
            if not start or not end or not 0 < minutes(start, end) <= 1440:
                raise HTTPException(422, '실제 출퇴근 순서와 날짜를 확인해 주세요. 자정을 넘긴 경우 퇴근일을 입력해 주세요.')
            if end.astimezone(zone).date() > ledger.as_of:
                raise HTTPException(422, '실제 퇴근일이 확인된 근태 기간 이후입니다.')
            basis.update(record_id=record.id if record else None, record_revision=record.revision if record else None)
            return basis, []
        calendar = self.call('check_team_calendar', Calendar, team_id=ledger.team_id,
                             start=str(application.start), end=str(application.end))
        if calendar.team_id != ledger.team_id or (calendar.start, calendar.end) != (application.start, application.end):
            deny('요청 기간의 소속 팀 일정만 확인할 수 있어요.')
        basis.update(calendar_revision=calendar.revision)
        return basis, [f'{day} · {message}' for day, message in calendar.conflicts]

    def submit(self, application, basis, receipt_id):
        self.require('attendance.submit', {'employee', 'manager', 'hr'})
        if not self.config.writes:
            raise HTTPException(423, '회사 전자결재의 신청 연결 승인 상태를 확인해 주세요.')
        result = self.call(APPLICATION_TOOLS[application.kind], Submission,
                           application=application.model_dump(mode='json'), basis=basis, idempotency_key=receipt_id)
        if (result.employee_id != self.actor.employee_id or result.idempotency_key != receipt_id
                or result.status != 'submitted'):
            raise HTTPException(502, '전자결재 접수 확인 정보가 신청과 일치하는지 확인해 주세요.')
        return result

    def plan(self, team, start, end, assignments=None):
        self.require('attendance.plan', {'manager', 'hr'})
        if team not in self.actor.team_ids:
            deny('담당 팀의 교대 일정만 준비할 수 있어요.')
        if not 0 <= (end - start).days <= 30:
            raise HTTPException(422, '교대 일정은 최대 31일 범위를 입력해 주세요.')
        bundle = self.call('get_schedule_inputs', PlanningBundle, team_id=team, start=str(start), end=str(end))
        if (bundle.team_id, bundle.start, bundle.end) != (team, start, end):
            deny('담당 팀의 교대 일정만 준비할 수 있어요.')
        try:
            selected, issues = draft_schedule(bundle, assignments)
        except ValueError:
            raise HTTPException(422, '교대 일정의 근무조와 담당 팀원을 확인해 주세요.') from None
        return bundle, selected, issues
