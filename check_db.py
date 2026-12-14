import sqlite3
import glob

for file in glob.glob("*.db"):
    conn = sqlite3.connect(file)
    print("\n", file)

    for table in ["announcements", "comments"]:
        try:
            count = conn.execute(
                f"SELECT COUNT(*) FROM {table}"
            ).fetchone()[0]
            print(table, count)
        except sqlite3.OperationalError:
            print(table, "not found")

    conn.close()