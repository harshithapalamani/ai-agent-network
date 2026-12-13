
import sqlite3
import json
import os

DB_PATH = os.getenv("DB_PATH", "asama.db")


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def safe_json_load(value, fallback):
    try:
        return json.loads(value) if value else fallback
    except (json.JSONDecodeError, TypeError):
        return fallback


def initialize_database():
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS announcements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                publisher TEXT NOT NULL,
                announcement TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                analysis TEXT,
                recipients TEXT,
                decisions TEXT
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                announcement_id INTEGER NOT NULL,
                agent TEXT NOT NULL,
                reply TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                FOREIGN KEY (announcement_id)
                    REFERENCES announcements(id)
                    ON DELETE CASCADE
            )
        """)


def deserialize_announcement(row):
    item = dict(row)
    item["analysis"] = safe_json_load(item.get("analysis"), {})
    item["recipients"] = safe_json_load(item.get("recipients"), [])
    item["decisions"] = safe_json_load(item.get("decisions"), [])
    return item


def save_announcement(item):
    with get_connection() as conn:
        cursor = conn.execute("""
            INSERT INTO announcements
            (publisher, announcement, timestamp, analysis, recipients, decisions)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            item["publisher"],
            item["announcement"],
            item["timestamp"],
            json.dumps(item.get("analysis", {})),
            json.dumps(item.get("recipients", [])),
            json.dumps(item.get("decisions", []))
        ))

        return cursor.lastrowid


def get_announcements():
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT * FROM announcements
            ORDER BY id DESC
        """).fetchall()

    return [deserialize_announcement(row) for row in rows]


def get_announcement(announcement_id):
    with get_connection() as conn:
        row = conn.execute("""
            SELECT * FROM announcements WHERE id = ?
        """, (announcement_id,)).fetchone()

    return deserialize_announcement(row) if row else None


def save_comment(announcement_id, agent, reply, timestamp):
    with get_connection() as conn:
        cursor = conn.execute("""
            INSERT INTO comments
            (announcement_id, agent, reply, timestamp)
            VALUES (?, ?, ?, ?)
        """, (announcement_id, agent, reply, timestamp))

        return cursor.lastrowid


def get_comments(announcement_id):
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT * FROM comments
            WHERE announcement_id = ?
            ORDER BY id ASC
        """, (announcement_id,)).fetchall()

    return [dict(row) for row in rows]


def get_all_comments():
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT * FROM comments
            ORDER BY id ASC
        """).fetchall()

    return [dict(row) for row in rows]


def get_notification_count():
    with get_connection() as conn:
        row = conn.execute("""
            SELECT COUNT(*) AS total
            FROM announcements
        """).fetchone()

    return row["total"]
