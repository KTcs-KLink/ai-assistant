"""Build the Workers form catalog and owner-bound fictional HR records."""

import argparse
from dataclasses import asdict
from datetime import date
import json
from pathlib import Path
import sys

from prepare_local import APP, HERE, insert, read_json, seed

sys.path.insert(0, str(APP))
from scripts.prepare_hr_payroll_demo import fixture
from server import calculation_data, hr_welfare, hr_work_catalog, hr_work_store
from server.hr_report_profiles import PROFILES, REQUIRED_DETAILS


def tidy_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def catalog():
    forms = {}
    for key, template in hr_work_catalog.FORMS.items():
        if key in PROFILES:
            continue
        forms[key] = {
            **asdict(template),
            "staff_only": key in hr_work_catalog.STAFF_TEMPLATES,
            "is_certificate": key in hr_work_catalog.CERTIFICATES,
        }
    report_profiles = {}
    for key, profile in PROFILES.items():
        report_profiles[key] = {
            "title": profile.title,
            "overview_title": profile.overview_title,
            "details": [dict(key=field.key, label=field.label, required=field.key in REQUIRED_DETAILS)
                        for field in profile.details],
            "sections": [dict(key=section.key, label=section.label,
                              columns=[dict(key=field.key, label=field.label) for field in section.columns])
                         for section in profile.sections],
        }
    tasks = [dict(key=key, domain=domain, example=example, pattern=pattern)
             for key, domain, example, pattern in hr_work_catalog.TASKS if key in forms]
    return dict(domains=hr_work_catalog.DOMAINS, forms=forms, reports=report_profiles, tasks=tasks)


def columns(source, keys):
    return [[row.get(key) for key in keys] for row in source]


def table(title, labels, rows):
    return dict(title=title, columns=labels, rows=rows, synthetic=True)


def leave_view(rows):
    effective = date(2026, 11, 30)
    ledger = [row for row in rows if row["approval_status"] == "approved"
              and date.fromisoformat(row["effective_date"]) <= effective <= date.fromisoformat(row["expires_at"])]
    groups = {}
    for row in ledger:
        grant, use = groups.setdefault((row["grant_batch_id"], row["expires_at"]), [0, 0])
        amount = row["quantity_minutes"]
        if row["event_type"] == "grant":
            grant += amount
        else:
            use += amount if row["event_type"] == "use" else -amount
        groups[(row["grant_batch_id"], row["expires_at"])] = [grant, use]
    return table("연차 잔여 현황 · 2026-11-30", ["만료일", "부여(분)", "사용(분)", "잔여(시간)"],
                 [[expires, grant, use, (grant - use) / 60] for (_, expires), (grant, use) in groups.items()])


def views(records, payroll, employee_id, staff):
    relevant = {key: [row for row in rows if row.get("employee_id") == employee_id]
                for key, rows in payroll.items()}
    schedules = {row["worked_on"]: row for row in records.get("planned_schedules", [])}
    schedules.update((row["worked_on"], row) for row in relevant["work_schedules"])
    return {
        "인사정보": table("내 인사정보", ["구분", "내용"], [
            [label, records["profile"][key]] for key, label in [
                ("department", "소속"), ("role", "직무"), ("position", "직책"),
                ("employment", "고용형태"), ("joined", "입사일"),
            ]
        ]),
        "인사발령 이력": table("내 인사발령 이력", ["발령일", "부서", "직책", "직무"],
                           columns(records["assignments"], ("day", "department", "position", "role"))),
        "온보딩 체크리스트": table("내 입사 체크리스트", ["업무", "상태"], records["onboarding"]),
        "퇴사 업무 체크리스트": table("내 퇴사 체크리스트", ["업무", "상태"], records["offboarding"]),
        "4대 보험 가입 기록": table("내 사회보험 시연 기록", ["보험", "상태", "확인할 항목"], records["insurance"]),
        "출퇴근 기록": table("내 출퇴근 기록", ["근무일", "출근", "퇴근", "휴게(분)", "실근무(분)", "연장(분)", "야간(분)"],
                          columns(sorted(relevant["attendance_records"], key=lambda row: row["worked_on"], reverse=True),
                                  ("worked_on", "check_in_at", "check_out_at", "break_minutes", "actual_minutes",
                                   "overtime_minutes", "night_minutes"))),
        "근무표": table("내 근무표", ["근무일", "예정 출근", "예정 퇴근", "휴게(분)", "구분"],
                      columns(sorted(schedules.values(), key=lambda row: row["worked_on"], reverse=True),
                              ("worked_on", "planned_start", "planned_end", "break_minutes", "day_type"))),
        "모바일 근태 기록": table("내 모바일 출퇴근 기록", ["근무일", "출근", "퇴근", "휴게(분)"],
                               columns(records["mobile"], ("day", "start", "end", "break_minutes"))),
        "개인 업무 일정": table("내 업무 일정", ["시작일", "종료일", "일정"],
                              columns(records["calendar"], ("start", "end", "title"))),
        "출장 이력": table("내 출장 일정과 상태", ["번호", "시작일", "종료일", "출장지", "목적", "상태"],
                        columns(records["trips"], ("id", "start", "end", "destination", "purpose", "status"))),
        "연차 잔여": leave_view(relevant["leave_ledger"]),
        "급여명세서": table("내 급여명세서", ["기준월", "항목", "금액(원)", "통상임금 포함"],
                        columns(relevant["payroll_items"], ("period", "item_label", "amount_krw", "ordinary_wage_included"))),
        "급여 정산 내역": table("내 월별 급여 정산", ["기준월", "정산 상태", "세금(원)", "사회보험(원)", "실수령액(원)"],
                              columns(records["pay_statements"], ("period", "status", "tax", "social", "net"))),
        "연간 소득": table("내 연간 소득 확인", ["귀속연도", "총급여(원)", "원천징수(원)"],
                          columns(records["annual_income"], ("year", "gross", "withholding"))),
        "수당 지급내역": table("내 근무수당 지급 시연 기록", ["기준월", "기준일", "수당", "금액(원)"],
                           columns(records["paid_allowances"], ("period", "through", "kind", "amount"))),
        "연말정산 서류": table("내 연말정산 서류 확인", ["서류", "상태", "확인할 항목"], records["tax"]),
        "교육 이수 현황": table("내 교육 이수 및 마감일", ["교육 과정", "필수", "마감일", "상태"],
                             columns(records["training"], ("name", "required", "due", "state"))),
        **({"지원서류 시연 접수": table("채용 시연 지원자 자료", ["지원 번호", "접수 서류", "확인 사항"],
                             [[row["number"], ", ".join(row["received"]), " / ".join(row["observations"])]
                              for row in records["candidates"]])} if staff else {}),
    }


def write_ledger_fixture(directory, payroll, accounts):
    with (directory / "ledger.sql").open("w", encoding="utf-8", newline="\n") as output:
        output.write((HERE / "ledger_schema.sql").read_text(encoding="utf-8") + "\n")
        for username, employee_id in accounts.items():
            employee = next(row for row in payroll["employees"] if row["employee_id"] == employee_id)
            schedules = {row["worked_on"]: row for row in payroll["work_schedules"]
                         if row["employee_id"] == employee_id and row["approval_status"] == "approved"}
            for row in payroll["attendance_records"]:
                day = row["worked_on"]
                if row["employee_id"] != employee_id or row["approval_status"] != "approved" or day not in schedules:
                    continue
                values = (row["check_in_at"], row["check_out_at"], row["break_minutes"], row["actual_minutes"],
                          row["overtime_minutes"], row["night_minutes"])
                output.write(seed(insert("team_attendance_current", username, day, schedules[day]["day_type"],
                                         employee["standard_day_minutes"], *values, 1)))
            for period in payroll["payroll_periods"]:
                if (period["employee_id"] != employee_id or period["status"] != "basis_verified"
                        or not period["ordinary_wage_confirmed"] or not period["items_complete"]
                        or employee["employment_type"] != "regular_full_time" or employee["standard_week_minutes"] != 2400):
                    continue
                items = [row for row in payroll["payroll_items"] if row["employee_id"] == employee_id
                         and row["period"] == period["period"]]
                if not items or any(type(row["ordinary_wage_included"]) is not bool for row in items):
                    continue
                wage = sum(row["amount_krw"] for row in items if row["ordinary_wage_included"])
                if wage > 0:
                    output.write(seed(insert("team_payroll_basis", username, period["period"], wage, 209 * 60,
                                             period["source_revision"])))


def prepare(snapshot):
    directory = snapshot.resolve()
    if not directory.is_relative_to(HERE / ".local"):
        raise ValueError("Choose the existing Workers team snapshot")
    configuration = read_json(directory / "wrangler.json")
    if configuration["vars"]["KLINK_RUNTIME_SCOPE"] != "TEAM_CLOUD_DEMO":
        raise ValueError("Use the dedicated synthetic team configuration")
    data = catalog()
    internal = directory / "assets/__private"
    internal.mkdir(exist_ok=True)
    (internal / "team-work-catalog.json").write_text(tidy_json(data), encoding="utf-8")
    payroll = fixture()
    if any(row["is_synthetic"] is not True for rows in payroll.values() for row in rows):
        raise ValueError("Cloud records must use the project synthetic fixture")
    accounts = {}
    welfare_seeds = []
    with (directory / "portal.sql").open("w", encoding="utf-8", newline="\n") as output:
        output.write((HERE / "portal_schema.sql").read_text(encoding="utf-8") + "\n")
        for username, scenario in (("hr.a", "complete"), ("hr.b", "missing_night")):
            employee_id, label = calculation_data.SCENARIOS[scenario]
            accounts[username] = employee_id
            records = hr_work_store.example_data({"scenario": scenario})
            output.write(seed(insert("team_work_profiles", username, label,
                                     records["profile"]["department"], employee_id)))
            for kind, content in views(records, payroll, employee_id, username == "hr.a").items():
                output.write(seed(insert("team_personal_views", username, kind, tidy_json(content))))
            employee = next(row for row in payroll["employees"] if row["employee_id"] == employee_id)
            facts = {"active": employee["active"], **hr_welfare.demo_facts(scenario)}
            statement = seed(insert("team_personal_views", username, "welfare_facts", tidy_json(facts)))
            output.write(statement)
            welfare_seeds.append(statement)
    (directory / "welfare.sql").write_text("".join(welfare_seeds), encoding="utf-8", newline="\n")
    write_ledger_fixture(directory, payroll, accounts)
    return {"forms": len(data["forms"]), "reports": len(data["reports"]),
            "domains": len(data["domains"]), "profile_accounts": 2}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    print(tidy_json(prepare(args.snapshot)))
