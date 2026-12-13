import os
from flask import Flask, request, jsonify, render_template
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

from ai_engine import agents, route_post, generate_agent_response
from database import (
    initialize_database,
    save_announcement,
    get_announcements,
    get_announcement,
    save_comment,
    get_comments,
    get_all_comments
)

app = Flask(__name__)
initialize_database()


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/api/agents", methods=["GET"])
def get_agents():
    return jsonify(agents)


@app.route("/api/dashboard", methods=["GET"])
def dashboard():
    announcements = get_announcements()
    comments = get_all_comments()

    return jsonify({
        "total_announcements": len(announcements),
        "total_replies": len(comments),
        "total_agents": len(agents),
        "recent_announcements": announcements[:5]
    })


@app.route("/api/announcements", methods=["POST"])
def publish_announcement():
    data = request.get_json(silent=True) or {}

    publisher = data.get("publisher", "").strip()
    post = data.get("announcement", "").strip()

    if publisher not in agents:
        return jsonify({"error": "Invalid publisher"}), 400

    if not post:
        return jsonify({"error": "Announcement is required"}), 400

    try:
        result = route_post(post, publisher)

        item = {
            "publisher": publisher,
            "announcement": post,
            "timestamp": datetime.now().isoformat(),
            "analysis": result["analysis"],
            "recipients": result["recipients"],
            "decisions": result["decisions"]
        }

        item["id"] = save_announcement(item)

        return jsonify(item), 201

    except Exception as e:
        app.logger.exception("Announcement routing failed")
        return jsonify({"error": "Announcement processing failed"}), 500


@app.route("/api/inbox/<agent>", methods=["GET"])
def agent_inbox(agent):
    if agent not in agents:
        return jsonify({"error": "Unknown agent"}), 404

    inbox = [
        item for item in get_announcements()
        if agent in item["recipients"]
    ]

    return jsonify(inbox)


@app.route("/api/generate-reply", methods=["POST"])
def generate_reply():
    data = request.get_json(silent=True) or {}

    agent = data.get("agent", "")
    announcement_id = data.get("announcement_id")

    if agent not in agents:
        return jsonify({"error": "Invalid agent"}), 400

    if not announcement_id:
        return jsonify({"error": "Select an announcement"}), 400

    announcement = get_announcement(announcement_id)

    if not announcement or agent not in announcement["recipients"]:
        return jsonify({"error": "Announcement not found in this agent's inbox"}), 404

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
    data = request.get_json(silent=True) or {}

    agent = data.get("agent", "")
    announcement_id = data.get("announcement_id")
    reply = data.get("reply", "").strip()

    if agent not in agents:
        return jsonify({"error": "Invalid agent"}), 400

    if not announcement_id or not reply:
        return jsonify({"error": "Announcement and reply are required"}), 400

    if reply == "NO_RESPONSE":
        return jsonify({"error": "This agent decided not to respond"}), 400

    announcement = get_announcement(announcement_id)

    if not announcement or agent not in announcement["recipients"]:
        return jsonify({"error": "Announcement not found in this agent's inbox"}), 404

    comment_id = save_comment(
        announcement_id,
        agent,
        reply,
        datetime.now().isoformat()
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
        if item["publisher"] == company or company in item["recipients"]:
            item["comments"] = [
                c for c in comments
                if c["announcement_id"] == item["id"]
            ]
            result.append(item)

    return jsonify(result)


if __name__ == "__main__":
    app.run(debug=True)
