"""Prepare a repeatable D1 import of the two signed-in 8890 simulation profiles."""

import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from prepare_local import quote
from prepare_portal import tidy_json, views, write_ledger_fixture
from server import calculation_data, hr_welfare, hr_work_store


TEAM_SCENARIOS = {"hr.a": "complete", "hr.b": "missing_night"}


def work_data(database, owner):
    return {kind: json.loads(body) for kind, body in database.execute(
        "SELECT kind,body FROM hr_work_data WHERE owner=?", (owner,))}


def verified_work_data(database, account):
    with closing(sqlite3.connect(":memory:")) as generated:
        generated.execute("CREATE TABLE hr_work_data(owner TEXT, kind TEXT, body TEXT, PRIMARY KEY(owner,kind))")
        hr_work_store.provision_personal(generated, account)
        expected = work_data(generated, account["id"])
    actual = work_data(database, account["id"])
    if any(actual.get(kind) != value for kind, value in expected.items()):
        raise ValueError(f"{account['username']} contains records outside the generated demonstration fixture.")
    return {kind: actual[kind] for kind in expected}


def verified_payroll(database, account):
    rows_by_table = {table: {} for table in calculation_data.TABLES}
    snapshots = database.execute(
        "SELECT period,body,sha256 FROM snapshots WHERE account_id=? AND tenant_id=? ORDER BY period",
        (account["id"], calculation_data.TENANT),
    ).fetchall()
    if not snapshots:
        raise ValueError(f"{account['username']} does not have any local payroll snapshots.")
    for period, body, digest in snapshots:
        if sha256(body.encode("utf-8")).hexdigest() != digest:
            raise ValueError(f"{account['username']} {period} does not match its stored snapshot digest.")
        payload = json.loads(body)
        query = calculation_data.DataQuery(kind="leave", scenario=account["scenario"], period=period)
        calculation_data.checked_rows(payload, query)
        for table, rows in payload.items():
            rows_by_table[table].update((json.dumps(row, sort_keys=True), row) for row in rows)
    return {table: list(rows.values()) for table, rows in rows_by_table.items()}, len(snapshots)


def stage(database_path: Path, output: Path):
    payroll = {table: [] for table in calculation_data.TABLES}
    employees = {}
    view_rows = []
    inventory = {}
    source = database_path.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(source, uri=True)) as database:
        database.row_factory = sqlite3.Row
        database.execute("PRAGMA query_only=ON")
        database.execute("BEGIN")
        for username, scenario in TEAM_SCENARIOS.items():
            employee_id, _ = calculation_data.SCENARIOS[scenario]
            account = database.execute(
                "SELECT id,username,scenario FROM accounts WHERE username=? AND active=1 AND tenant_id=? "
                "AND employee_id=? AND scenario=?", (username, calculation_data.TENANT, employee_id, scenario),
            ).fetchone()
            if account is None:
                raise ValueError(f"The local simulation profile for {username} was not found.")
            records = verified_work_data(database, account)
            own_payroll, count = verified_payroll(database, account)
            own_views = views(records, own_payroll, employee_id, username == "hr.a")
            own_views["welfare_facts"] = {"active": True, **records[hr_welfare.DEMO_FACTS_KIND]}
            view_rows.extend((username, kind, tidy_json(content)) for kind, content in own_views.items())
            for table, rows in own_payroll.items():
                payroll[table].extend(rows)
            employees[username] = employee_id
            inventory[username] = {"snapshots": count, "record_views": len(own_views),
                                   "attendance_rows": len(own_payroll["attendance_records"])}

    output.mkdir(parents=True, exist_ok=True)
    values = ",\n".join("(" + ", ".join(map(quote, row)) + ")" for row in view_rows)
    (output / "personal-views.sql").write_text(
        "INSERT INTO team_personal_views(owner,kind,content) VALUES\n" + values +
        "\nON CONFLICT(owner,kind) DO UPDATE SET content=excluded.content;\n", encoding="utf-8",
    )
    write_ledger_fixture(output, payroll, employees)
    return inventory


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(tidy_json(stage(args.database, args.output)))
