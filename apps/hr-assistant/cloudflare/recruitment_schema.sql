CREATE TABLE IF NOT EXISTS team_open_jobs (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL REFERENCES demo_accounts(username),
  title TEXT NOT NULL,
  department TEXT NOT NULL,
  duties TEXT NOT NULL,
  requirements TEXT NOT NULL,
  employment TEXT NOT NULL,
  documents TEXT NOT NULL,
  opens_on TEXT NOT NULL,
  closes_on TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0,1)),
  created INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS team_open_jobs_owner ON team_open_jobs(owner,created DESC);

CREATE TABLE IF NOT EXISTS team_job_submissions (
  id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL REFERENCES team_open_jobs(id),
  display_name TEXT NOT NULL,
  email TEXT NOT NULL,
  submitted INTEGER NOT NULL,
  UNIQUE (job_id,email)
);

CREATE TABLE IF NOT EXISTS team_job_documents (
  id TEXT PRIMARY KEY,
  submission_id TEXT NOT NULL REFERENCES team_job_submissions(id),
  filename TEXT NOT NULL,
  content BLOB NOT NULL,
  hash TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS team_job_documents_submission ON team_job_documents(submission_id);
