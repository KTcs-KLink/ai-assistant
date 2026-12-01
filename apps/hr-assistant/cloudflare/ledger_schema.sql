CREATE TABLE IF NOT EXISTS team_attendance_current (
  owner TEXT NOT NULL REFERENCES team_work_profiles(username),
  day TEXT NOT NULL,
  day_type TEXT NOT NULL CHECK (day_type IN ('workday','holiday')),
  standard_minutes INTEGER NOT NULL CHECK (standard_minutes BETWEEN 1 AND 1440),
  check_in_at TEXT,
  check_out_at TEXT,
  break_minutes INTEGER CHECK (break_minutes BETWEEN 0 AND 1440),
  actual_minutes INTEGER CHECK (actual_minutes BETWEEN 1 AND 1440),
  overtime_minutes INTEGER CHECK (overtime_minutes BETWEEN 0 AND 1440),
  night_minutes INTEGER CHECK (night_minutes BETWEEN 0 AND 480),
  revision INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (owner,day)
);

CREATE TABLE IF NOT EXISTS team_payroll_basis (
  owner TEXT NOT NULL REFERENCES team_work_profiles(username),
  period TEXT NOT NULL,
  ordinary_monthly_krw INTEGER NOT NULL CHECK (ordinary_monthly_krw > 0),
  standard_month_minutes INTEGER NOT NULL CHECK (standard_month_minutes > 0),
  source_revision TEXT NOT NULL,
  PRIMARY KEY (owner,period)
);

CREATE TABLE IF NOT EXISTS team_ledger_events (
  work_id TEXT PRIMARY KEY REFERENCES team_work_items(id),
  attempt_id TEXT NOT NULL UNIQUE,
  owner TEXT NOT NULL REFERENCES team_work_profiles(username),
  category TEXT NOT NULL CHECK (category IN ('attendance','allowance')),
  day TEXT NOT NULL,
  work_kind TEXT,
  prior_value TEXT NOT NULL CHECK (json_valid(prior_value)),
  posted_value TEXT NOT NULL CHECK (json_valid(posted_value)),
  reviewer TEXT NOT NULL REFERENCES demo_accounts(username),
  created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS team_ledger_by_owner
  ON team_ledger_events(owner,category,day);

CREATE UNIQUE INDEX IF NOT EXISTS team_allowance_day_kind
  ON team_ledger_events(owner,day,work_kind) WHERE category='allowance';
