"""SQLite storage: demo customer accounts plus conversations, escalations and traces.

SQLite keeps the project easy to run. Every query uses parameters (no string
formatting), so swapping to PostgreSQL later only means changing the driver.
"""
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from app import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY, name TEXT, email TEXT, country TEXT,
    verified INTEGER, balance REAL, currency TEXT, two_factor INTEGER,
    password_changed_at REAL
);
CREATE TABLE IF NOT EXISTS withdrawals (
    id TEXT PRIMARY KEY, user_id TEXT, amount REAL, method TEXT,
    status TEXT, created_at REAL, note TEXT
);
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT,
    status TEXT DEFAULT 'bot', created_at REAL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id INTEGER,
    role TEXT, content TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS escalations (
    id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id INTEGER,
    user_id TEXT, reason TEXT, summary TEXT, status TEXT DEFAULT 'open',
    created_at REAL
);
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, category TEXT,
    description TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id INTEGER,
    user_message TEXT, steps TEXT, outcome TEXT, latency_ms INTEGER,
    created_at REAL
);
"""

DAY = 86400


def _seed(conn: sqlite3.Connection) -> None:
    now = time.time()
    users = [
        ("u1001", "Aisha Khan", "aisha@example.com", "AE", 1, 1520.50, "USD", 1, now - 30 * DAY),
        ("u1002", "Rahul Mehta", "rahul@example.com", "IN", 0, 240.00, "USD", 0, now - 90 * DAY),
        ("u1003", "Lena Novak", "lena@example.com", "DE", 1, 89.10, "EUR", 0, now - 3600),
        ("u1004", "Carlos Ruiz", "carlos@example.com", "BR", 1, 0.0, "USD", 1, now - 200 * DAY),
    ]
    conn.executemany("INSERT INTO users VALUES (?,?,?,?,?,?,?,?,?)", users)
    withdrawals = [
        ("W-5001", "u1001", 300.0, "e-wallet", "completed", now - 5 * DAY, ""),
        ("W-5002", "u1001", 500.0, "card", "processing", now - 2 * DAY, "Sent to card provider"),
        ("W-5003", "u1003", 50.0, "e-wallet", "pending", now - 3 * 3600,
         "Security review: password changed in the last 48 hours"),
        ("W-5004", "u1004", 120.0, "card", "rejected", now - 10 * DAY,
         "Card expired. Please add a valid withdrawal method"),
    ]
    conn.executemany("INSERT INTO withdrawals VALUES (?,?,?,?,?,?,?)", withdrawals)


def init_db(path: str | None = None) -> None:
    path = path or config.DB_PATH
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as conn:
        conn.executescript(SCHEMA)
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            _seed(conn)


@contextmanager
def get_conn():
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# ---------- small helpers used by the API and the agent ----------

def get_user(user_id: str) -> dict | None:
    with get_conn() as c:
        row = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return dict(row) if row else None


def list_users() -> list[dict]:
    with get_conn() as c:
        return [dict(r) for r in c.execute("SELECT id, name FROM users ORDER BY id")]


def get_withdrawals(user_id: str) -> list[dict]:
    with get_conn() as c:
        rows = c.execute(
            "SELECT * FROM withdrawals WHERE user_id=? ORDER BY created_at DESC", (user_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def create_conversation(user_id: str) -> int:
    with get_conn() as c:
        cur = c.execute(
            "INSERT INTO conversations (user_id, status, created_at) VALUES (?, 'bot', ?)",
            (user_id, time.time()),
        )
        return cur.lastrowid


def get_conversation(conv_id: int) -> dict | None:
    with get_conn() as c:
        row = c.execute("SELECT * FROM conversations WHERE id=?", (conv_id,)).fetchone()
        return dict(row) if row else None


def set_conversation_status(conv_id: int, status: str) -> None:
    with get_conn() as c:
        c.execute("UPDATE conversations SET status=? WHERE id=?", (status, conv_id))


def add_message(conv_id: int, role: str, content: str) -> None:
    with get_conn() as c:
        c.execute(
            "INSERT INTO messages (conversation_id, role, content, created_at) VALUES (?,?,?,?)",
            (conv_id, role, content, time.time()),
        )


def get_messages(conv_id: int, limit: int | None = None) -> list[dict]:
    with get_conn() as c:
        rows = c.execute(
            "SELECT role, content, created_at FROM messages WHERE conversation_id=? ORDER BY id",
            (conv_id,),
        ).fetchall()
    msgs = [dict(r) for r in rows]
    return msgs[-limit:] if limit else msgs


def create_escalation(conv_id: int, user_id: str, reason: str, summary: str) -> int:
    with get_conn() as c:
        cur = c.execute(
            "INSERT INTO escalations (conversation_id, user_id, reason, summary, created_at) "
            "VALUES (?,?,?,?,?)",
            (conv_id, user_id, reason, summary, time.time()),
        )
        c.execute("UPDATE conversations SET status='human' WHERE id=?", (conv_id,))
        return cur.lastrowid


def list_escalations(status: str = "open") -> list[dict]:
    with get_conn() as c:
        rows = c.execute(
            "SELECT * FROM escalations WHERE status=? ORDER BY created_at DESC", (status,)
        ).fetchall()
        return [dict(r) for r in rows]


def close_escalation(esc_id: int) -> None:
    with get_conn() as c:
        row = c.execute("SELECT conversation_id FROM escalations WHERE id=?", (esc_id,)).fetchone()
        c.execute("UPDATE escalations SET status='closed' WHERE id=?", (esc_id,))
        if row:
            c.execute("UPDATE conversations SET status='bot' WHERE id=?", (row[0],))


def create_ticket(user_id: str, category: str, description: str) -> int:
    with get_conn() as c:
        cur = c.execute(
            "INSERT INTO tickets (user_id, category, description, created_at) VALUES (?,?,?,?)",
            (user_id, category, description, time.time()),
        )
        return cur.lastrowid


def save_trace(conv_id: int, user_message: str, steps: list, outcome: str, latency_ms: int) -> None:
    with get_conn() as c:
        c.execute(
            "INSERT INTO traces (conversation_id, user_message, steps, outcome, latency_ms, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (conv_id, user_message, json.dumps(steps), outcome, latency_ms, time.time()),
        )


def stats() -> dict:
    with get_conn() as c:
        rows = c.execute("SELECT outcome, COUNT(*) n, AVG(latency_ms) l FROM traces GROUP BY outcome").fetchall()
    by = {r["outcome"]: {"count": r["n"], "avg_latency_ms": round(r["l"] or 0)} for r in rows}
    total = sum(v["count"] for v in by.values())
    resolved = by.get("answered", {}).get("count", 0)
    return {
        "total_messages": total,
        "by_outcome": by,
        "bot_resolution_rate": round(resolved / total, 3) if total else None,
    }
