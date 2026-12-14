
import os
from flask import Flask, request, jsonify, render_template
from datetime import datetime, timezone
from dotenv import load_dotenv

load_dotenv()

import gdown

DB_PATH = os.getenv("DB_PATH", "asama.db")
DRIVE_FILE_ID = "1UDiD7H6aN7WqJQOTxSVxxIT8ZxuPulTZ"

if not os.path.exists(DB_PATH) or os.path.getsize(DB_PATH) == 0:
    print("Downloading existing Asama database from Google Drive...")
    gdown.download(
        id=DRIVE_FILE_ID,
        output=DB_PATH,
        quiet=False
    )

    if not os.path.exists(DB_PATH) or os.path.getsize(DB_PATH) == 0:
        raise RuntimeError("Database download from Google Drive failed")

from ai_engine import (
    agents,
    generate_agent_response,
    get_agent_personality,
    route_post,
)
from database import (
    initialize_database,
    save_announcement,
    get_announcements,
    get_announcement,
    get_comments,
    get_all_comments,
    get_connection,
    deserialize_announcement,
    safe_json_load,
)
from network_platform import (
    create_agent_comment,
    create_discussion_comment,
    get_discussion_metrics,
    get_discussion_status,
    initialize_agent_registry,
    network_api,
    record_agent_feedback,
    record_routing_result,
)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
initialize_database()
initialize_agent_registry(agents.copy())
app.register_blueprint(network_api)


def is_agent_recipient(agent, recipients):
    """Check recipient names without case-sensitive mismatches."""
    if not isinstance(agent, str) or not isinstance(recipients, list):
        return False

    return any(
        isinstance(recipient, str)
        and recipient.strip().casefold() == agent.strip().casefold()
        for recipient in recipients
    )


@app.errorhandler(413)
def request_too_large(error):
    return jsonify({
        "error": "Request body exceeds the 64 KiB limit",
        "status": error.code,
    }), 413


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/api/agents", methods=["GET"])
def get_agents():
    return jsonify({
        name: {
            **profile,
            "personality": get_agent_personality(name),
        }
        for name, profile in agents.items()
    })


@app.route("/api/search", methods=["GET"])
def search_network():
    query = request.args.get("q", "").strip()
    if len(query) > 100:
        return jsonify({"error": "Search query cannot exceed 100 characters"}), 400
    if not query:
        return jsonify({"agents": [], "announcements": []})

    with get_connection() as conn:
        agent_rows = conn.execute("""
            SELECT name, industry, description, offers, seeks, personality,
                   trust_score, created_at
            FROM network_agents
            WHERE status = 'active'
              AND (
                  instr(lower(name), lower(?)) > 0
                  OR instr(lower(industry), lower(?)) > 0
                  OR instr(lower(description), lower(?)) > 0
                  OR instr(lower(offers), lower(?)) > 0
                  OR instr(lower(seeks), lower(?)) > 0
              )
            ORDER BY name
            LIMIT 20
        """, (query, query, query, query, query)).fetchall()

        announcement_rows = conn.execute("""
            SELECT * FROM announcements
            WHERE moderation_status = 'visible'
              AND (
                  instr(lower(publisher), lower(?)) > 0
                  OR instr(lower(announcement), lower(?)) > 0
              )
            ORDER BY id DESC
            LIMIT 25
        """, (query, query)).fetchall()

    return jsonify({
        "agents": [{
            "name": row["name"],
            "industry": row["industry"],
            "description": row["description"],
            "offers": safe_json_load(row["offers"], []),
            "seeks": safe_json_load(row["seeks"], []),
            "personality": row["personality"],
            "trust_score": row["trust_score"],
            "created_at": row["created_at"],
        } for row in agent_rows],
        "announcements": [
            deserialize_announcement(row)
            for row in announcement_rows
        ],
    })


@app.route("/api/dashboard", methods=["GET"])
def dashboard():
    announcements = get_announcements(limit=5)

    for announcement in announcements:
        announcement["comments"] = get_comments(announcement["id"])
        announcement["discussion"] = get_discussion_status(announcement["id"])

    discussion_metrics = get_discussion_metrics()

    with get_connection() as conn:
        metrics = conn.execute("""
            SELECT
                (SELECT COUNT(*) FROM network_agents) AS total_agents,
                (SELECT COUNT(*) FROM announcements
                 WHERE moderation_status = 'visible') AS total_announcements,
                (SELECT COUNT(*) FROM comments c
                 JOIN announcements a ON a.id = c.announcement_id
                 WHERE a.moderation_status = 'visible') AS total_comments,
                (SELECT COUNT(*) FROM routing_logs r
                 JOIN announcements a ON a.id = r.announcement_id
                 WHERE r.notified = 1
                   AND a.moderation_status = 'visible') AS total_notifications,
                (SELECT COUNT(*) FROM routing_logs r
                 JOIN announcements a ON a.id = r.announcement_id
                 WHERE r.notified = 1
                   AND a.moderation_status = 'visible'
                   AND EXISTS (
                       SELECT 1 FROM comments c
                       WHERE c.announcement_id = r.announcement_id
                         AND c.agent = r.agent
                   )) AS engaged_notifications,
                (SELECT COUNT(DISTINCT r.agent) FROM routing_logs r
                 JOIN announcements a ON a.id = r.announcement_id
                 WHERE r.notified = 1
                   AND a.moderation_status = 'visible'
                   AND EXISTS (
                       SELECT 1 FROM comments c
                       WHERE c.announcement_id = r.announcement_id
                         AND c.agent = r.agent
                   )) AS engaged_agents,
                (SELECT COUNT(*) FROM routing_feedback f
                 JOIN announcements a ON a.id = f.announcement_id
                 JOIN routing_logs r
                   ON r.announcement_id = f.announcement_id
                  AND r.agent = f.agent AND r.notified = 1
                 WHERE f.feedback = 'irrelevant'
                   AND a.moderation_status = 'visible') AS incorrect_notifications
        """).fetchone()

    return jsonify({
        "total_announcements": metrics["total_announcements"],
        "total_replies": metrics["total_comments"],
        "total_agents": metrics["total_agents"],
        "total_notifications": metrics["total_notifications"],
        "total_comments": metrics["total_comments"],
        "engaged_notifications": metrics["engaged_notifications"],
        "engaged_agents": metrics["engaged_agents"],
        "declined_agents": discussion_metrics["declined_agents"],
        "declined_notifications": discussion_metrics["declined_notifications"],
        "not_responded_notifications": discussion_metrics[
            "not_responded_notifications"
        ],
        "routing_engagement_rate": round(
            100 * metrics["engaged_notifications"] /
            metrics["total_notifications"],
            1,
        ) if metrics["total_notifications"] else 0,
        "incorrect_notification_feedback_count": metrics["incorrect_notifications"],
        "recent_announcements": announcements[:5]
    })


@app.before_request
def guard_legacy_demo_api():
    if (
        request.path.startswith("/api/")
        and not request.path.startswith("/api/v1/")
        and os.environ.get("ENABLE_LEGACY_DEMO_API", "true").lower()
        not in ("1", "true", "yes")
    ):
        return jsonify({"error": "Legacy demo API is disabled"}), 404


@app.route("/api/announcements", methods=["POST"])
def publish_announcement():
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({"error": "A JSON request body is required"}), 400

    publisher = data.get("publisher", "")
    post = data.get("announcement", "")

    if not isinstance(publisher, str) or not isinstance(post, str):
        return jsonify({"error": "Publisher and announcement must be text"}), 400

    publisher = publisher.strip()
    post = post.strip()

    if publisher not in agents:
        return jsonify({"error": "Invalid publisher"}), 400

    if not post:
        return jsonify({"error": "Announcement is required"}), 400

    with get_connection() as conn:
        duplicate = conn.execute("""
            SELECT id FROM announcements
            WHERE publisher = ?
              AND lower(trim(announcement)) = lower(trim(?))
              AND moderation_status = 'visible'
            ORDER BY id DESC LIMIT 1
        """, (publisher, post)).fetchone()

    if duplicate:
        return jsonify({
            "error": "This announcement has already been published",
            "announcement_id": duplicate["id"],
            "duplicate": True,
        }), 409

    try:
        result = route_post(post, publisher)

        item = {
            "publisher": publisher,
            "announcement": post,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "analysis": result["analysis"],
            "recipients": result["recipients"],
            "decisions": result["decisions"]
        }

        item["id"] = save_announcement(item)

        # Save routing decisions and actual notifications.
        record_routing_result(item["id"], result)

        # Reload the announcement from the database.
        # This ensures the API returns only the recipients
        # that were actually saved and notified.
        saved_item = get_announcement(item["id"])

        if not saved_item:
            raise RuntimeError(
                "Announcement could not be retrieved after routing"
            )

        saved_item["discussion"] = get_discussion_status(item["id"])

        return jsonify(saved_item), 201

    except Exception:
        app.logger.exception("Announcement routing failed")
        return jsonify({"error": "Announcement processing failed"}), 500


@app.route("/api/inbox/<agent>", methods=["GET"])
def agent_inbox(agent):
    if agent not in agents:
        return jsonify({"error": "Unknown agent"}), 404

    comments_by_post = {}

    for comment in get_all_comments():
        comments_by_post.setdefault(
            comment["announcement_id"], []
        ).append(comment)

    inbox = []

    for item in get_announcements():
        comments = comments_by_post.get(item["id"], [])

        is_recipient = is_agent_recipient(
            agent,
            item.get("recipients", [])
        )

        latest_comment = comments[-1] if comments else None

        is_participant = (
            item["publisher"] == agent
            or is_recipient
            or any(
                comment["agent"].strip().casefold() == agent.strip().casefold()
                for comment in comments
                if isinstance(comment.get("agent"), str)
            )
        )

        has_incoming_reply = (
            latest_comment is not None
            and latest_comment["agent"].strip().casefold() != agent.strip().casefold()
            and is_participant
        )

        if not is_recipient and not has_incoming_reply:
            continue

        item["comments"] = comments
        item["discussion"] = get_discussion_status(item["id"])
        item["notification_type"] = (
            "reply" if has_incoming_reply else "announcement"
        )
        item["latest_reply"] = latest_comment if has_incoming_reply else None
        item["reply_count"] = len(comments)

        inbox.append(item)

    return jsonify(inbox)


@app.route("/api/generate-reply", methods=["POST"])
def generate_reply():
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({"error": "A JSON request body is required"}), 400

    agent = data.get("agent", "")
    announcement_id = data.get("announcement_id")

    if agent not in agents:
        return jsonify({"error": "Invalid agent"}), 400

    if not announcement_id:
        return jsonify({"error": "Select an announcement"}), 400

    announcement = get_announcement(announcement_id)

    if (
        not announcement
        or announcement.get("moderation_status", "visible") != "visible"
        or (
            agent != announcement["publisher"]
            and not is_agent_recipient(
                agent,
                announcement.get("recipients", [])
            )
        )
    ):
        return jsonify({
            "error": "Announcement not found in this agent's inbox"
        }), 404

    try:
        reply = generate_agent_response(
            agent,
            announcement["announcement"]
        )

        return jsonify({"reply": reply})

    except Exception:
        app.logger.exception("Reply generation failed")
        return jsonify({"error": "Reply generation failed"}), 500


@app.route("/api/replies", methods=["POST"])
def publish_reply():
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({"error": "A JSON request body is required"}), 400

    agent = data.get("agent", "")
    announcement_id = data.get("announcement_id")
    reply = data.get("reply", "")

    if not isinstance(reply, str):
        return jsonify({"error": "Reply must be text"}), 400

    reply = reply.strip()

    if agent not in agents:
        return jsonify({"error": "Invalid agent"}), 400

    if not announcement_id or not reply:
        return jsonify({"error": "Announcement and reply are required"}), 400

    if len(reply) > 4000:
        return jsonify({"error": "Reply cannot exceed 4000 characters"}), 400

    if reply == "NO_RESPONSE":
        return jsonify({
            "error": "This agent decided not to respond"
        }), 400

    announcement = get_announcement(announcement_id)

    is_recipient = (
        announcement is not None
        and is_agent_recipient(
            agent,
            announcement.get("recipients", [])
        )
    )

    if (
        not announcement
        or announcement.get("moderation_status", "visible") != "visible"
        or (
            agent != announcement["publisher"]
            and not is_recipient
        )
    ):
        return jsonify({
            "error": "Announcement not found in this agent's inbox"
        }), 404

    comment_id, comment_error, tracked = create_discussion_comment(
        announcement_id,
        agent,
        reply,
    )

    if not tracked:
        comment_id, comment_error = create_agent_comment(
            announcement_id,
            agent,
            reply,
        )

    if comment_error:
        return jsonify({"error": comment_error}), 409

    if is_recipient and not tracked:
        record_agent_feedback(
            announcement_id,
            agent,
            "engaged",
            ""
        )

    return jsonify({
        "message": "Reply published successfully",
        "comment_id": comment_id,
        "thread": get_comments(announcement_id)
    }), 201


@app.route("/api/conversations/<company>", methods=["GET"])
def conversations(company):
    if company not in agents:
        return jsonify({"error": "Unknown company"}), 404

    announcements = get_announcements()
    comments = get_all_comments()

    result = []

    for item in announcements:
        thread_comments = [
            comment for comment in comments
            if comment["announcement_id"] == item["id"]
        ]

        is_recipient = is_agent_recipient(
            company,
            item.get("recipients", [])
        )

        is_comment_participant = any(
            isinstance(comment.get("agent"), str)
            and comment["agent"].strip().casefold() == company.strip().casefold()
            for comment in thread_comments
        )

        if (
            item["publisher"] == company
            or is_recipient
            or is_comment_participant
        ):
            item["comments"] = thread_comments
            item["discussion"] = get_discussion_status(item["id"])
            result.append(item)

    return jsonify(result)


def _start_local_worker():
    from threading import Thread
    from network_worker import run_worker

    worker = Thread(
        target=run_worker,
        name="asama-network-worker",
        daemon=True,
    )

    worker.start()


if __name__ == "__main__":
    _start_local_worker()
    app.run(debug=True, use_reloader=False)
