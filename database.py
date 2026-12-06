import os
import sqlite3

DB_PATH = os.getenv("DB_PATH", "bot.db")


def _conn():
    return sqlite3.connect(DB_PATH)


def init_db():
    with _conn() as c:
        c.execute(
            "CREATE TABLE IF NOT EXISTS sources ("
            "username TEXT PRIMARY KEY COLLATE NOCASE, active INTEGER NOT NULL DEFAULT 1)"
        )
        c.execute(
            "CREATE TABLE IF NOT EXISTS posted ("
            "hash TEXT PRIMARY KEY, source TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)"
        )


def add_source_channel(username: str) -> bool:
    """Yangi qo'shilsa True, allaqachon faol bo'lsa False."""
    with _conn() as c:
        row = c.execute("SELECT active FROM sources WHERE username=?", (username,)).fetchone()
        if row is None:
            c.execute("INSERT INTO sources (username, active) VALUES (?, 1)", (username,))
            return True
        if row[0] == 0:
            c.execute("UPDATE sources SET active=1 WHERE username=?", (username,))
            return True
        return False


def remove_source_channel(username: str):
    with _conn() as c:
        c.execute("UPDATE sources SET active=0 WHERE username=?", (username,))


def list_active_sources():
    with _conn() as c:
        rows = c.execute("SELECT username FROM sources WHERE active=1 ORDER BY username").fetchall()
    return [{"username": r[0]} for r in rows]


def is_active_source(username: str) -> bool:
    with _conn() as c:
        return c.execute(
            "SELECT 1 FROM sources WHERE username=? AND active=1", (username,)
        ).fetchone() is not None


def is_duplicate(h: str) -> bool:
    with _conn() as c:
        return c.execute("SELECT 1 FROM posted WHERE hash=?", (h,)).fetchone() is not None


def save_hash(h: str, source: str):
    with _conn() as c:
        c.execute("INSERT OR IGNORE INTO posted (hash, source) VALUES (?, ?)", (h, source))


def get_stats():
    with _conn() as c:
        n_sources = c.execute("SELECT COUNT(*) FROM sources WHERE active=1").fetchone()[0]
        n_posted = c.execute("SELECT COUNT(*) FROM posted").fetchone()[0]
    return n_sources, n_posted
