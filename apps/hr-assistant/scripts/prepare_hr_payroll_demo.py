"""Build explicit fictional HRIS seed data and an additive hosted migration."""
from datetime import date,datetime,timedelta,timezone
import calendar
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT.parent/'outputs/klink_hr_db_calculations_20261114'
TENANT='KLINK_HR_DEMO'
VERSION='hr-payroll-synthetic-20261114-v1'
PREFIX='klink_hr_demo_'

TABLES={
 'employees':"employee_id text, scenario text not null, display_label text not null, department_id text not null, employment_type text not null, hire_date date not null, active boolean not null, week_start_weekday integer check(week_start_weekday between 0 and 6), standard_day_minutes integer not null, standard_week_minutes integer not null, source_system text not null, source_revision text not null, primary key(tenant_id,employee_id), unique(tenant_id,scenario)",
 'payroll_periods':"employee_id text, period text, status text not null check(status in ('basis_verified','draft')), ordinary_wage_confirmed boolean not null, items_complete boolean not null, currency text not null check(currency='KRW'), source_system text not null, source_revision text not null, primary key(tenant_id,employee_id,period), foreign key(tenant_id,employee_id) references public.klink_hr_demo_employees(tenant_id,employee_id)",
 'payroll_items':"employee_id text, period text, item_code text, item_label text not null, amount_krw bigint not null check(amount_krw>=0), ordinary_wage_included boolean, source_system text not null, source_revision text not null, primary key(tenant_id,employee_id,period,item_code), foreign key(tenant_id,employee_id,period) references public.klink_hr_demo_payroll_periods(tenant_id,employee_id,period)",
 'attendance_periods':"employee_id text, period text, complete_through date not null, status text not null check(status in ('closed_to_date','partial')), source_revision text not null, primary key(tenant_id,employee_id,period), foreign key(tenant_id,employee_id) references public.klink_hr_demo_employees(tenant_id,employee_id)",
 'work_schedules':"employee_id text, worked_on date, day_type text not null check(day_type in ('workday','holiday')), planned_start timestamptz not null, planned_end timestamptz not null, break_minutes integer not null check(break_minutes>=0), timezone text not null, approval_status text not null check(approval_status in ('approved','pending')), source_revision text not null, primary key(tenant_id,employee_id,worked_on), foreign key(tenant_id,employee_id) references public.klink_hr_demo_employees(tenant_id,employee_id)",
 'attendance_records':"employee_id text, worked_on date, check_in_at timestamptz, check_out_at timestamptz, break_minutes integer, actual_minutes integer check(actual_minutes between 1 and 1440), overtime_minutes integer check(overtime_minutes between 0 and 1440), night_minutes integer check(night_minutes between 0 and 480), approval_status text not null check(approval_status in ('approved','pending','rejected')), source_system text not null, source_revision text not null, note text not null, primary key(tenant_id,employee_id,worked_on), foreign key(tenant_id,employee_id,worked_on) references public.klink_hr_demo_work_schedules(tenant_id,employee_id,worked_on)",
 'leave_ledger':"employee_id text, entry_id text, grant_batch_id text not null, event_type text not null check(event_type in ('grant','use','cancel_use')), quantity_minutes integer not null check(quantity_minutes>=0 and quantity_minutes%30=0), effective_date date not null, expires_at date not null, approval_status text not null check(approval_status in ('approved','pending')), source_system text not null, source_revision text not null, primary key(tenant_id,employee_id,entry_id), foreign key(tenant_id,employee_id) references public.klink_hr_demo_employees(tenant_id,employee_id)"
}


def fixture():
    tables={name:[] for name in TABLES}
    def add(name,**row):tables[name].append(dict(tenant_id=TENANT,is_synthetic=True,dataset_version=VERSION,**row))
    profiles=[('DEMO-E001','complete','시연 직원 A · 데이터 완비','2024-01-02'),
              ('DEMO-E002','missing_night','시연 직원 B · 야간시간 누락','2025-07-01'),
              ('DEMO-E003','unverified_wage','시연 직원 C · 통상임금 미확인','2026-04-01')]
    for employee,scenario,label,hired in profiles:
        add('employees',employee_id=employee,scenario=scenario,display_label=label,department_id='DEMO-SUPPORT',employment_type='regular_full_time',hire_date=hired,active=True,week_start_weekday=0,standard_day_minutes=480,standard_week_minutes=2400,source_system='SYNTHETIC_EMPLOYEE_MASTER',source_revision='employee-v1')
        for period in ['2026-10','2026-11']:
            verified=scenario!='unverified_wage'
            add('payroll_periods',employee_id=employee,period=period,status='basis_verified' if verified else 'draft',ordinary_wage_confirmed=verified,items_complete=verified,currency='KRW',source_system='SYNTHETIC_PAYROLL',source_revision=period+'-basis-v1')
            basic,job,position=(2500000,300000,335000) if employee=='DEMO-E001' else (3400000,480000,300000) if employee=='DEMO-E002' else (2500000,200000,100000)
            if period=='2026-10' and employee=='DEMO-E001':position=200000
            for code,label,amount,included in [('BASE','기본급',basic,True),('JOB','고정 직무수당',job,True),('POSITION','고정 직책수당',position,True if verified else None),('MEAL','별도 식대',200000,False)]:
                add('payroll_items',employee_id=employee,period=period,item_code=code,item_label=label,amount_krw=amount,ordinary_wage_included=included,source_system='SYNTHETIC_PAYROLL',source_revision=period+'-item-v1')
            y,m=map(int,period.split('-'));through=date(y,m,calendar.monthrange(y,m)[1] if m==10 else 13)
            add('attendance_periods',employee_id=employee,period=period,complete_through=str(through),status='closed_to_date',source_revision=period+'-attendance-close-v1')
            for day in (date(y,m,1)+timedelta(days=n) for n in range(through.day)):
                holiday=employee=='DEMO-E001' and day==date(2026,11,7)
                if day.weekday()>=5 and not holiday:continue
                overtime=120 if employee=='DEMO-E001' and day in [date(2026,11,12),date(2026,11,13)] else 120 if employee=='DEMO-E002' and day==date(2026,11,13) else 0
                late=employee in ['DEMO-E001','DEMO-E002'] and day==date(2026,11,13)
                actual=360 if holiday else 480+overtime
                start=datetime(day.year,day.month,day.day,14 if late else 9,tzinfo=timezone(timedelta(hours=9)))
                rest=0 if holiday else 60
                check_out=start+timedelta(minutes=actual+rest)
                add('work_schedules',employee_id=employee,worked_on=str(day),day_type='holiday' if holiday else 'workday',planned_start=start.isoformat(),planned_end=(start+timedelta(minutes=(360 if holiday else 480)+rest)).isoformat(),break_minutes=rest,timezone='Asia/Seoul',approval_status='approved',source_revision='schedule-v1')
                night=None if late and employee=='DEMO-E002' else 120 if late else 0
                add('attendance_records',employee_id=employee,worked_on=str(day),check_in_at=start.isoformat(),check_out_at=check_out.isoformat(),break_minutes=rest,actual_minutes=actual,overtime_minutes=overtime,night_minutes=night,approval_status='approved',source_system='SYNTHETIC_ATTENDANCE',source_revision='attendance-v1',note='실무형 시연값. 늦은 근무는 22~23시 휴게, 정산 근무일은 시작일.' if late else '실무형 시연값. 승인된 정산 시간.')
        batch=employee+'-2026';expires='2027-01-01' if employee=='DEMO-E001' else '2027-06-30' if employee=='DEMO-E002' else '2027-03-31'
        if employee=='DEMO-E003':grants=[(f'2026-{m:02}-01',480) for m in range(5,12)]
        else:grants=[('2026-01-02' if employee=='DEMO-E001' else '2026-07-01',15*480)]
        for i,(effective,minutes) in enumerate(grants):add('leave_ledger',employee_id=employee,entry_id=f'GRANT-{i+1}',grant_batch_id=batch,event_type='grant',quantity_minutes=minutes,effective_date=effective,expires_at=expires,approval_status='approved',source_system='SYNTHETIC_LEAVE',source_revision='leave-v1')
        usage=[('2026-06-10',16*60),('2026-09-15',24*60)] if employee=='DEMO-E001' else [('2026-09-15',36*60)] if employee=='DEMO-E002' else [('2026-10-05',12*60)]
        for i,(effective,minutes) in enumerate(usage):add('leave_ledger',employee_id=employee,entry_id=f'USE-{i+1}',grant_batch_id=batch,event_type='use',quantity_minutes=minutes,effective_date=effective,expires_at=expires,approval_status='approved',source_system='SYNTHETIC_LEAVE',source_revision='leave-v1')
        add('leave_ledger',employee_id=employee,entry_id='PENDING-USE',grant_batch_id=batch,event_type='use',quantity_minutes=480,effective_date='2026-11-16',expires_at=expires,approval_status='pending',source_system='SYNTHETIC_LEAVE',source_revision='leave-pending-v1')
    return tables


def literal(value):
    if value is None:return 'null'
    if isinstance(value,bool):return 'true' if value else 'false'
    if isinstance(value,int):return str(value)
    return "'"+str(value).replace("'","''")+"'"


def migration(tables):
    sql=['-- Fictional operational-style HR data only. No real employee data.']
    for name,columns in TABLES.items():
        table='public.'+PREFIX+name
        sql += [f"create table {table} (tenant_id text not null default '{TENANT}' check(tenant_id='{TENANT}'), is_synthetic boolean not null default true check(is_synthetic), dataset_version text not null default '{VERSION}', {columns});",
                f"alter table {table} enable row level security;",
                f"revoke all on {table} from public, anon, authenticated;",
                f"grant select on {table} to anon, authenticated;",
                f"create policy synthetic_demo_read on {table} for select to anon, authenticated using (is_synthetic and tenant_id='{TENANT}');",
                f"comment on table {table} is 'Fictional HR demo only; never store real employee data. Read-only API.';"]
        for row in tables[name]:sql.append(f"insert into {table} ({','.join(row)}) values ({','.join(literal(v) for v in row.values())});")
    parts=[]
    for name in TABLES:
        table='public.'+PREFIX+name
        where=f"r.tenant_id='{TENANT}' and r.employee_id=p_employee_id and r.is_synthetic"
        if name in ['payroll_periods','payroll_items','attendance_periods']:where+=" and r.period=to_char(p_month,'YYYY-MM')"
        if name in ['work_schedules','attendance_records']:where+=" and r.worked_on>=date_trunc('month',p_month)::date and r.worked_on<(date_trunc('month',p_month)+interval '1 month')::date"
        if name=='leave_ledger':where+=" and r.effective_date<(date_trunc('month',p_month)+interval '1 month')::date and r.expires_at>=date_trunc('month',p_month)::date"
        parts.append(literal(name)+f", coalesce((select jsonb_agg(to_jsonb(r)) from {table} r where {where}),'[]'::jsonb)")
    sql += ["create function public.klink_hr_demo_calculation_snapshot(p_employee_id text,p_month date) returns jsonb language sql stable security invoker set search_path='' as $$ select jsonb_build_object("+','.join(parts)+") $$;",
            'revoke all on function public.klink_hr_demo_calculation_snapshot(text,date) from public, anon, authenticated;',
            'grant execute on function public.klink_hr_demo_calculation_snapshot(text,date) to anon, authenticated;']
    return '\n'.join(sql)+'\n'


if __name__=='__main__':
    OUT.mkdir(parents=True,exist_ok=True);tables=fixture()
    path=ROOT/'supabase/migrations/20261114_hr_payroll_synthetic.sql';path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(migration(tables),encoding='utf-8')
    (OUT/'synthetic-dataset.json').write_text(json.dumps(tables,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'dataset':VERSION,'synthetic':True,'counts':{name:len(rows) for name,rows in tables.items()},'migration':str(path)},ensure_ascii=False))
