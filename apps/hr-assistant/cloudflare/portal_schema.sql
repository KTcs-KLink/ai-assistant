CREATE TABLE IF NOT EXISTS team_work_profiles (
  username TEXT PRIMARY KEY REFERENCES demo_accounts(username),
  author TEXT NOT NULL,
  department TEXT NOT NULL,
  employee_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team_personal_views (
  owner TEXT NOT NULL REFERENCES demo_accounts(username),
  kind TEXT NOT NULL,
  content TEXT NOT NULL CHECK (json_valid(content)),
  PRIMARY KEY (owner, kind)
);

CREATE TABLE IF NOT EXISTS team_work_items (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL REFERENCES demo_accounts(username),
  template TEXT NOT NULL,
  values_json TEXT NOT NULL CHECK (json_valid(values_json)),
  status TEXT NOT NULL CHECK (status IN ('submitted','returned','approved','cancelled')),
  review_step INTEGER NOT NULL DEFAULT 0,
  revision INTEGER NOT NULL DEFAULT 1,
  note TEXT NOT NULL DEFAULT '',
  reviewer TEXT REFERENCES demo_accounts(username),
  created INTEGER NOT NULL,
  updated INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS team_work_owner ON team_work_items(owner,updated DESC);
CREATE INDEX IF NOT EXISTS team_work_status ON team_work_items(status,updated DESC);
