
import sqlite3
import json
import sys
from pathlib import Path
from collections import defaultdict

SOURCE_DB = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("asama_network.db")
TARGET_DB = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("asama.db")


def parse_json(value, default):
    if value is None or value == "":
        return default

    if isinstance(value, (list, dict)):
        return value

    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return default


def migrate():

    if not SOURCE_DB.exists():
        print(f"Source database not found: {SOURCE_DB}")
        return

    if TARGET_DB.exists():
        print(f"Target database already exists: {TARGET_DB}")
        print("Rename it or choose another target filename.")
        return

    source = sqlite3.connect(SOURCE_DB)
    source.row_factory = sqlite3.Row

    target = sqlite3.connect(TARGET_DB)

    try:
        source_announcements = source.execute(
            "SELECT * FROM announcements ORDER BY id"
        ).fetchall()

        source_comments = source.execute(
            "SELECT * FROM comments ORDER BY id"
        ).fetchall()

        # Validate the old database structure.
        announcement_columns = {
            row["name"]
            for row in source.execute(
                "PRAGMA table_info(announcements)"
            )
        }

        comment_columns = {
            row["name"]
            for row in source.execute(
                "PRAGMA table_info(comments)"
            )
        }

        required_announcements = {
            "id", "time", "publisher", "post",
            "recipients", "decisions", "analysis"
        }

        required_comments = {
            "id", "time", "agent", "publisher",
            "announcement", "reply"
        }

        if not required_announcements.issubset(announcement_columns):
            raise ValueError(
                f"Unexpected announcements columns: {announcement_columns}"
            )

        if not required_comments.issubset(comment_columns):
            raise ValueError(
                f"Unexpected comments columns: {comment_columns}"
            )

        # Create the current application's schema.
        target.execute("PRAGMA foreign_keys = ON")

        target.execute("""
            CREATE TABLE announcements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                publisher TEXT NOT NULL,
                announcement TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                analysis TEXT,
                recipients TEXT,
                decisions TEXT
            )
        """)

        target.execute("""
            CREATE TABLE comments (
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

        # Insert announcements, preserving their IDs.
        announcement_lookup = defaultdict(list)

        for row in source_announcements:

            recipients = parse_json(row["recipients"], [])
            decisions = parse_json(row["decisions"], [])
            analysis = parse_json(row["analysis"], {})

            target.execute("""
                INSERT INTO announcements (
                    id,
                    publisher,
                    announcement,
                    timestamp,
                    analysis,
                    recipients,
                    decisions
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                row["id"],
                row["publisher"],
                row["post"],
                row["time"] or "",
                json.dumps(analysis, ensure_ascii=False),
                json.dumps(recipients, ensure_ascii=False),
                json.dumps(decisions, ensure_ascii=False)
            ))

            key = (row["publisher"], row["post"])
            announcement_lookup[key].append(row["id"])

        # Link old replies to their corresponding announcement.
        for row in source_comments:

            key = (row["publisher"], row["announcement"])
            matching_ids = announcement_lookup.get(key, [])

            if len(matching_ids) != 1:
                raise ValueError(
                    f"Cannot uniquely identify announcement for "
                    f"comment ID {row['id']}. Matches: {matching_ids}"
                )

            announcement_id = matching_ids[0]

            target.execute("""
                INSERT INTO comments (
                    id,
                    announcement_id,
                    agent,
                    reply,
                    timestamp
                )
                VALUES (?, ?, ?, ?, ?)
            """, (
                row["id"],
                announcement_id,
                row["agent"],
                row["reply"],
                row["time"] or ""
            ))

        target.commit()

        # Verify migrated records and foreign keys.
        announcement_count = target.execute(
            "SELECT COUNT(*) FROM announcements"
        ).fetchone()[0]

        reply_count = target.execute(
            "SELECT COUNT(*) FROM comments"
        ).fetchone()[0]

        violations = target.execute(
            "PRAGMA foreign_key_check"
        ).fetchall()

        if violations:
            raise ValueError(f"Foreign key errors: {violations}")

        print("\nMigration successful!")
        print(f"Announcements migrated: {announcement_count}")
        print(f"Replies migrated: {reply_count}")
        print(f"New database: {TARGET_DB.resolve()}")
        print(f"Original database preserved: {SOURCE_DB.resolve()}")

    except Exception:
        target.rollback()

        if TARGET_DB.exists():
            target.close()
            TARGET_DB.unlink()

        raise

    finally:
        source.close()
        try:
            target.close()
        except Exception:
            pass


if __name__ == "__main__":
    migrate()
