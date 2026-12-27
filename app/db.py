"""SQLite storage. This stands in for STARS, so all data in it is made up."""
import os
import sqlite3
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS student (
    id INTEGER PRIMARY KEY,
    account_id TEXT NOT NULL UNIQUE,      -- "ms:<oid>", "demo:<name>" or "fake:<n>"
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    college TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS module (code TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS idx (
    number TEXT PRIMARY KEY,
    module TEXT NOT NULL REFERENCES module(code),
    capacity INTEGER NOT NULL,
    college TEXT                          -- NULL means open to every college
);
CREATE TABLE IF NOT EXISTS class_time (
    idx TEXT NOT NULL REFERENCES idx(number),
    day INTEGER NOT NULL,                 -- 0 = Monday
    start INTEGER NOT NULL,               -- minutes after midnight
    end INTEGER NOT NULL,
    weeks TEXT NOT NULL CHECK (weeks IN ('all', 'odd', 'even'))
);
CREATE TABLE IF NOT EXISTS enrolment (
    student INTEGER NOT NULL REFERENCES student(id),
    module TEXT NOT NULL REFERENCES module(code),
    idx TEXT NOT NULL REFERENCES idx(number),
    PRIMARY KEY (student, module)
);
CREATE TABLE IF NOT EXISTS request (
    id INTEGER PRIMARY KEY,
    student INTEGER NOT NULL REFERENCES student(id),
    module TEXT NOT NULL REFERENCES module(code),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'matched', 'cancelled')),
    rounds_waited INTEGER NOT NULL DEFAULT 0,
    link INTEGER                          -- two requests sharing a link move together
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_request
    ON request(student, module) WHERE status = 'active';
CREATE TABLE IF NOT EXISTS choice (
    request INTEGER NOT NULL REFERENCES request(id),
    idx TEXT NOT NULL REFERENCES idx(number),
    rank INTEGER NOT NULL,
    PRIMARY KEY (request, idx)
);
CREATE TABLE IF NOT EXISTS round (
    id INTEGER PRIMARY KEY,
    ran_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    seed INTEGER NOT NULL                 -- lets a random draw be checked later
);
CREATE TABLE IF NOT EXISTS result (
    round INTEGER NOT NULL REFERENCES round(id),
    request INTEGER NOT NULL REFERENCES request(id),
    from_idx TEXT NOT NULL,
    to_idx TEXT,                          -- NULL means not matched
    kind TEXT NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (round, request)
);
"""


def connect(path=None):
    # Autocommit mode: every multi-step write goes through transaction().
    con = sqlite3.connect(
        path or os.environ.get("DATABASE", "swap.db"),
        isolation_level=None, check_same_thread=False, timeout=30,
    )
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    return con


@contextmanager
def transaction(con):
    """All or nothing. Takes the write lock first, so nothing changes under us."""
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")


def load_times(con):
    times = {row["number"]: [] for row in con.execute("SELECT number FROM idx")}
    for t in con.execute("SELECT * FROM class_time ORDER BY day, start"):
        times[t["idx"]].append((t["day"], t["start"], t["end"], t["weeks"]))
    return times
