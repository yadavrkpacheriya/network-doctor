-- Network Doctor Cloud - D1 schema. Run once after creating the D1 database (see README).
CREATE TABLE IF NOT EXISTS reports (
  device  TEXT NOT NULL,
  name    TEXT NOT NULL,
  kind    TEXT,
  body    TEXT,
  updated INTEGER,
  PRIMARY KEY (device, name)
);
CREATE INDEX IF NOT EXISTS idx_reports_kind ON reports(kind);
CREATE TABLE IF NOT EXISTS policies (
  device  TEXT PRIMARY KEY,
  json    TEXT,
  updated INTEGER
);
CREATE TABLE IF NOT EXISTS commands (
  id     INTEGER PRIMARY KEY AUTOINCREMENT,
  device TEXT,
  cmd    TEXT,
  arg    TEXT,
  at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_commands_device ON commands(device);
