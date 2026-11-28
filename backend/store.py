"""SQLite storage for the app: days, people, photos and build jobs.

The database lives at <data>/app.db, and each day's files at <data>/days/<day id>/
(the pipeline's day-folder layout). <data> is $RELIVE_DATA_DIR, or <repo>/backend/data.
"""
import os
import sqlite3
from pathlib import Path

BACKEND = Path(__file__).resolve().parent

SCHEMA = """
CREATE TABLE IF NOT EXISTS days (
  id TEXT PRIMARY KEY,
  name TEXT,
  date TEXT,
  host_person TEXT,
  genre TEXT,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS people (
  id TEXT,
  day_id TEXT,
  name TEXT,
  pronouns TEXT,
  color TEXT,
  selfie TEXT,
  consent INTEGER,
  created_at TEXT,
  PRIMARY KEY (day_id, id)
);
CREATE TABLE IF NOT EXISTS photos (
  id TEXT,
  day_id TEXT,
  person_id TEXT,
  file TEXT,
  taken_at TEXT,
  lat REAL,
  lng REAL,
  created_at TEXT,
  PRIMARY KEY (day_id, id)
);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  day_id TEXT,
  kind TEXT,
  status TEXT,
  progress TEXT,
  error TEXT,
  created_at TEXT,
  updated_at TEXT
);
"""


def data_dir() -> Path:
    """The data folder, created if missing. Read on every call so tests can point it elsewhere."""
    path = Path(os.environ.get("RELIVE_DATA_DIR") or BACKEND / "data")
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    return data_dir() / "app.db"


def day_dir(day_id: str) -> Path:
    """The day's folder: photos/<person>/, selfies/, people.json and out/, as the pipeline expects."""
    return data_dir() / "days" / day_id


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(db_path())
    conn.row_factory = sqlite3.Row
    return conn


def init() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
    conn.close()
