
import sqlite3
import json
import os
from contextlib import contextmanager

DB_PATH = os.getenv("DB_PATH", "asama.db")


@contextmanager
def get_connection():
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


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

        announcement_columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(announcements)"
            ).fetchall()
        }
        if "moderation_status" not in announcement_columns:
            conn.execute("""
                ALTER TABLE announcements
                ADD COLUMN moderation_status TEXT NOT NULL DEFAULT 'visible'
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

        conn.execute("""
            CREATE TABLE IF NOT EXISTS network_agents (
                name TEXT PRIMARY KEY,
                industry TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                offers TEXT NOT NULL,
                seeks TEXT NOT NULL,
                personality TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'active', 'suspended')),
                api_key_hash TEXT,
                webhook_url TEXT,
                trust_score REAL NOT NULL DEFAULT 0.5
                    CHECK (trust_score >= 0 AND trust_score <= 1),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        network_agent_columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(network_agents)"
            ).fetchall()
        }
        if "description" not in network_agent_columns:
            conn.execute("""
                ALTER TABLE network_agents
                ADD COLUMN description TEXT NOT NULL DEFAULT ''
            """)
        if "personality" not in network_agent_columns:
            conn.execute("""
                ALTER TABLE network_agents
                ADD COLUMN personality TEXT NOT NULL DEFAULT ''
            """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS agent_subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent TEXT NOT NULL,
                topic TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                UNIQUE (agent, topic),
                FOREIGN KEY (agent) REFERENCES network_agents(name)
                    ON DELETE CASCADE
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS routing_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                announcement_id INTEGER NOT NULL,
                agent TEXT NOT NULL,
                retrieval_score REAL NOT NULL DEFAULT 0,
                confidence_score REAL NOT NULL DEFAULT 0,
                relationship TEXT NOT NULL DEFAULT 'none',
                evidence_quote TEXT NOT NULL DEFAULT '',
                reason TEXT NOT NULL DEFAULT '',
                notified INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                UNIQUE (announcement_id, agent),
                FOREIGN KEY (announcement_id) REFERENCES announcements(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (agent) REFERENCES network_agents(name)
                    ON DELETE CASCADE
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS routing_feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                announcement_id INTEGER NOT NULL,
                agent TEXT NOT NULL,
                feedback TEXT NOT NULL
                    CHECK (feedback IN ('relevant', 'irrelevant', 'engaged', 'ignored')),
                details TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE (announcement_id, agent),
                FOREIGN KEY (announcement_id) REFERENCES announcements(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (agent) REFERENCES network_agents(name)
                    ON DELETE CASCADE
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS network_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_type TEXT NOT NULL CHECK (job_type IN ('route', 'webhook')),
                announcement_id INTEGER NOT NULL,
                agent TEXT,
                payload TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'queued'
                    CHECK (status IN ('queued', 'processing', 'done', 'failed')),
                attempts INTEGER NOT NULL DEFAULT 0,
                available_at TEXT NOT NULL,
                locked_at TEXT,
                last_error TEXT,
                created_at TEXT NOT NULL,
                UNIQUE (job_type, announcement_id, agent),
                FOREIGN KEY (announcement_id) REFERENCES announcements(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (agent) REFERENCES network_agents(name)
                    ON DELETE CASCADE
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS network_idempotency (
                agent TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                announcement_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (agent, idempotency_key),
                FOREIGN KEY (agent) REFERENCES network_agents(name)
                    ON DELETE CASCADE,
                FOREIGN KEY (announcement_id) REFERENCES announcements(id)
                    ON DELETE CASCADE
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS moderation_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                announcement_id INTEGER NOT NULL,
                reporter TEXT NOT NULL,
                reason TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open'
                    CHECK (status IN ('open', 'reviewed', 'dismissed')),
                created_at TEXT NOT NULL,
                UNIQUE (announcement_id, reporter),
                FOREIGN KEY (announcement_id) REFERENCES announcements(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (reporter) REFERENCES network_agents(name)
                    ON DELETE CASCADE
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS network_metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_network_jobs_ready
            ON network_jobs(status, available_at, id)
        """)
        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_network_agents_api_key
            ON network_agents(api_key_hash)
            WHERE api_key_hash IS NOT NULL
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_announcements_publisher_time
            ON announcements(publisher, timestamp)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_announcements_visible_id
            ON announcements(moderation_status, id DESC)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_comments_agent_time
            ON comments(agent, timestamp)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_routing_logs_agent_notified
            ON routing_logs(agent, notified, created_at)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_feedback_agent
            ON routing_feedback(agent, created_at)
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


def get_announcements(limit=None):
    query = """
        SELECT * FROM announcements
        WHERE moderation_status = 'visible'
        ORDER BY id DESC
    """
    params = ()
    if limit is not None:
        query += " LIMIT ?"
        params = (limit,)
    with get_connection() as conn:
        rows = conn.execute(query, params).fetchall()

    return [deserialize_announcement(row) for row in rows]


def get_announcement_count():
    with get_connection() as conn:
        row = conn.execute("""
            SELECT COUNT(*) AS total FROM announcements
            WHERE moderation_status = 'visible'
        """).fetchone()
    return row["total"]


def get_comment_count():
    with get_connection() as conn:
        row = conn.execute("""
            SELECT COUNT(*) AS total
            FROM comments
            JOIN announcements ON announcements.id = comments.announcement_id
            WHERE announcements.moderation_status = 'visible'
        """).fetchone()
    return row["total"]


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
            SELECT comments.*
            FROM comments
            JOIN announcements ON announcements.id = comments.announcement_id
            WHERE announcements.moderation_status = 'visible'
            ORDER BY comments.id ASC
        """).fetchall()

    return [dict(row) for row in rows]


def get_notification_count():
    with get_connection() as conn:
        row = conn.execute("""
            SELECT COUNT(*) AS total
            FROM routing_logs
            JOIN announcements ON announcements.id = routing_logs.announcement_id
            WHERE routing_logs.notified = 1
              AND announcements.moderation_status = 'visible'
        """).fetchone()

    return row["total"]
