import hashlib
import hmac
import json
import logging
import math
import os
import random
import re
import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from flask import Blueprint, jsonify, request

from ai_engine import (
    agents,
    generate_agent_response,
    get_agent_personality,
    has_unsupported_commitment,
    has_unsupported_numeric_claim,
    is_repetitive_reply,
    route_post,
    set_agent_profiles,
    set_agent_trust_score,
)
from database import (
    deserialize_announcement,
    get_announcement,
    get_comments,
    get_connection,
)


logger = logging.getLogger(__name__)
network_api = Blueprint("network_api", __name__, url_prefix="/api/v1")
MAX_POSTS_PER_MINUTE = 10
MAX_COMMENTS_PER_MINUTE = 20
MAX_DISCUSSION_ROUNDS = 3
MIN_REPLY_STAGGER_SECONDS = 0.25
MAX_REPLY_STAGGER_SECONDS = 0.5
MAX_JOB_ATTEMPTS = 8
AUTONOMOUS_REPLY_JOB_MODE = "autonomous_reply"
WEBHOOK_DELIVERY_JOB_MODE = "webhook_delivery"
DISCUSSION_METADATA_PREFIX = "discussion:"
AGENT_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .&'()-]{1,79}$")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _json_list(value):
    try:
        decoded = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return []
    return decoded if isinstance(decoded, list) else []


def _discussion_metadata_key(announcement_id):
    return f"{DISCUSSION_METADATA_PREFIX}{announcement_id}"


def _read_discussion_state(conn, announcement_id):
    row = conn.execute("""
        SELECT value FROM network_metadata WHERE key = ?
    """, (_discussion_metadata_key(announcement_id),)).fetchone()
    if not row:
        return None
    try:
        state = json.loads(row["value"])
    except (TypeError, json.JSONDecodeError):
        return None
    return state if isinstance(state, dict) else None


def _discussion_round_limit(state):
    stored_limit = state.get("max_rounds", MAX_DISCUSSION_ROUNDS)
    if isinstance(stored_limit, bool) or not isinstance(stored_limit, int):
        return MAX_DISCUSSION_ROUNDS
    return min(MAX_DISCUSSION_ROUNDS, max(1, stored_limit))


def _enforce_discussion_round_limit(conn, announcement_id, state):
    round_limit = _discussion_round_limit(state)
    state["max_rounds"] = round_limit
    if state.get("current_round", 0) < round_limit:
        return False
    state["status"] = "completed"
    state["completed_at"] = state.get("completed_at") or _now()
    _save_discussion_state(conn, announcement_id, state)
    conn.execute("""
        UPDATE network_jobs
        SET status = 'done', locked_at = NULL
        WHERE announcement_id = ? AND job_type = 'webhook'
          AND status IN ('queued', 'processing')
    """, (announcement_id,))
    return True


def _activate_discussion_if_pending(conn, announcement_id, state, agent, round_index):
    if (
        state
        and state.get("status") == "pending"
        and state.get("current_round") == round_index
        and agent in state.get("participants", [])
    ):
        state["status"] = "active"
        _save_discussion_state(conn, announcement_id, state)


def _save_discussion_state(conn, announcement_id, state):
    conn.execute("""
        INSERT INTO network_metadata (key, value)
        VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
    """, (
        _discussion_metadata_key(announcement_id),
        json.dumps(state, ensure_ascii=False),
    ))


def get_discussion_status(announcement_id):
    with get_connection() as conn:
        state = _read_discussion_state(conn, announcement_id)
        processing_jobs = (
            conn.execute("""
                SELECT agent, payload FROM network_jobs
                WHERE announcement_id = ? AND job_type = 'webhook'
                  AND status = 'processing'
            """, (announcement_id,)).fetchall()
            if state and state["status"] in {"pending", "active"}
            else []
        )
    if not state:
        return {
            "status": "completed",
            "round": 0,
            "rounds_completed": 0,
            "max_rounds": MAX_DISCUSSION_ROUNDS,
            "notified_agents": [],
            "typing_agents": [],
            "completed_at": None,
        }
    processing_agents = set()
    for job in processing_jobs:
        try:
            payload = json.loads(job["payload"] or "{}")
        except (TypeError, json.JSONDecodeError):
            logger.warning(
                "Ignoring invalid payload for in-progress job on announcement %s",
                announcement_id,
            )
            continue
        if (
            isinstance(payload, dict)
            and payload.get("round") == state["current_round"]
            and job["agent"] in state.get("participants", [])
        ):
            processing_agents.add(job["agent"])
    status = state["status"]
    if status == "pending" and processing_agents:
        status = "active"
    return {
        "status": status,
        "round": (
            state["current_round"] + 1
            if status in {"pending", "active"}
            else len(state.get("round_summaries", []))
        ),
        "rounds_completed": len(state.get("round_summaries", [])),
        "max_rounds": state.get("max_rounds", MAX_DISCUSSION_ROUNDS),
        "notified_agents": state.get("participants", []),
        "typing_agents": [
            agent
            for agent in state.get("participants", [])
            if agent in processing_agents
        ],
        "completed_at": state.get("completed_at"),
    }


def get_discussion_metrics():
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT m.value
            FROM network_metadata m
            JOIN announcements a
              ON a.id = CAST(substr(m.key, 12) AS INTEGER)
            WHERE m.key LIKE 'discussion:%'
              AND a.moderation_status = 'visible'
        """).fetchall()

    metrics = {
        "declined_agents": set(),
        "declined_notifications": 0,
        "not_responded_notifications": 0,
    }
    for row in rows:
        try:
            state = json.loads(row["value"])
        except (TypeError, json.JSONDecodeError):
            logger.warning("Skipping malformed discussion state in metrics")
            continue
        if not isinstance(state, dict):
            continue
        summaries = state.get("round_summaries", [])
        if isinstance(summaries, list) and summaries:
            first_round = summaries[0]
            decisions = (
                first_round.get("decisions", {})
                if isinstance(first_round, dict)
                else {}
            )
        elif state.get("current_round", 0) == 0:
            decisions = state.get("decisions", {})
        else:
            decisions = {}
        if not isinstance(decisions, dict):
            continue
        for agent, outcome in decisions.items():
            if outcome == "abstained":
                metrics["declined_agents"].add(agent)
                metrics["declined_notifications"] += 1
            elif outcome == "failed":
                metrics["not_responded_notifications"] += 1

    metrics["declined_agents"] = len(metrics["declined_agents"])
    return metrics


def _stagger_before_reply():
    time.sleep(random.uniform(
        MIN_REPLY_STAGGER_SECONDS,
        MAX_REPLY_STAGGER_SECONDS,
    ))


def _job_payload_for_agent(conn, agent, round_index):
    profile = conn.execute("""
        SELECT webhook_url FROM network_agents
        WHERE name = ? AND status = 'active'
    """, (agent,)).fetchone()
    if not profile:
        return None
    mode = (
        WEBHOOK_DELIVERY_JOB_MODE
        if profile["webhook_url"]
        else AUTONOMOUS_REPLY_JOB_MODE
    )
    return json.dumps({"mode": mode, "round": round_index})


def _queue_discussion_round(conn, announcement_id, participants, round_index):
    if round_index < 0 or round_index >= MAX_DISCUSSION_ROUNDS:
        return
    now = _now()
    for agent in participants:
        payload = _job_payload_for_agent(
            conn,
            agent,
            round_index,
        )
        if payload is None:
            continue
        conn.execute("""
            INSERT INTO network_jobs
                (job_type, announcement_id, agent, payload,
                 available_at, created_at)
            VALUES ('webhook', ?, ?, ?, ?, ?)
            ON CONFLICT(job_type, announcement_id, agent)
            DO UPDATE SET
                status = 'queued',
                attempts = 0,
                payload = excluded.payload,
                available_at = excluded.available_at,
                locked_at = NULL,
                last_error = NULL
        """, (announcement_id, agent, payload, now, now))


def _finish_job_for_round(conn, job, round_index, allow_failed=False):
    row = conn.execute("""
        SELECT status, payload FROM network_jobs WHERE id = ?
    """, (job["id"],)).fetchone()
    allowed_statuses = {"processing", "failed"} if allow_failed else {"processing"}
    if not row or row["status"] not in allowed_statuses:
        return False
    try:
        payload = json.loads(row["payload"] or "{}")
    except json.JSONDecodeError:
        return False
    if payload.get("round", 0) != round_index:
        return False
    conn.execute("""
        UPDATE network_jobs SET status = 'done', locked_at = NULL
        WHERE id = ?
    """, (job["id"],))
    return True


def _advance_discussion_if_ready(conn, announcement_id, state):
    participants = state["participants"]
    decisions = state["decisions"]
    round_limit = _discussion_round_limit(state)
    state["max_rounds"] = round_limit
    if any(agent not in decisions for agent in participants):
        return

    state["round_summaries"].append({
        "round": state["current_round"] + 1,
        "decisions": decisions.copy(),
        "reply_count": sum(value == "replied" for value in decisions.values()),
    })
    has_reply = any(value == "replied" for value in decisions.values())
    next_round = state["current_round"] + 1
    if has_reply and next_round < round_limit:
        state["current_round"] = next_round
        state["decisions"] = {}
        _queue_discussion_round(
            conn,
            announcement_id,
            participants,
            next_round,
        )
        return

    state["status"] = "completed"
    state["completed_at"] = _now()


def _record_autonomous_decision(
    job,
    outcome,
    reply=None,
    allow_failed=False,
):
    payload = json.loads(job.get("payload") or "{}")
    round_index = payload.get("round", 0)
    agent = job["agent"]
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        state = _read_discussion_state(conn, job["announcement_id"])
        if (
            not state
            or state["status"] != "active"
            or state["current_round"] != round_index
        ):
            _finish_job_for_round(
                conn,
                job,
                round_index,
                allow_failed=allow_failed,
            )
            return
        decisions = state["decisions"]
        if agent not in state["participants"]:
            _finish_job_for_round(
                conn,
                job,
                round_index,
                allow_failed=allow_failed,
            )
            return
        if agent in decisions:
            _finish_job_for_round(
                conn,
                job,
                round_index,
                allow_failed=allow_failed,
            )
            return
        if not _finish_job_for_round(
            conn,
            job,
            round_index,
            allow_failed=allow_failed,
        ):
            return

        if reply is not None:
            if not isinstance(reply, str) or not reply.strip() or len(reply.strip()) > 4000:
                raise ValueError("Autonomous reply must be 1-4000 characters")
            reply = reply.strip()
            normalized_reply = " ".join(reply.casefold().split())
            existing_comments = conn.execute("""
                SELECT agent, reply FROM comments
                WHERE announcement_id = ?
            """, (job["announcement_id"],)).fetchall()
            if any(
                item["agent"] == agent
                and " ".join(item["reply"].casefold().split()) == normalized_reply
                for item in existing_comments
            ):
                outcome = "abstained"
            else:
                conn.execute("""
                    INSERT INTO comments
                        (announcement_id, agent, reply, timestamp)
                    VALUES (?, ?, ?, ?)
                """, (job["announcement_id"], agent, reply, _now()))
                conn.execute("""
                    INSERT INTO routing_feedback
                        (announcement_id, agent, feedback, details, created_at)
                    VALUES (?, ?, 'engaged', '', ?)
                    ON CONFLICT(announcement_id, agent) DO NOTHING
                """, (job["announcement_id"], agent, _now()))
                outcome = "replied"

        decisions[agent] = outcome
        _advance_discussion_if_ready(conn, job["announcement_id"], state)
        _save_discussion_state(conn, job["announcement_id"], state)


def _agent_post_view(item, agent):
    if item["publisher"] != agent:
        item["decisions"] = [
            decision for decision in item["decisions"]
            if decision.get("agent") == agent
        ]
    item["discussion"] = get_discussion_status(item["id"])
    return item


def _profile_rows():
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT name, industry, description, offers, seeks, personality,
                   trust_score
            FROM network_agents
            WHERE status = 'active'
            ORDER BY name
        """).fetchall()
        subscriptions = conn.execute("""
            SELECT agent, topic
            FROM agent_subscriptions
            WHERE active = 1
            ORDER BY agent, topic
        """).fetchall()

    topics = {}
    for row in subscriptions:
        topics.setdefault(row["agent"], []).append(row["topic"])

    profiles = {}
    for row in rows:
        seeks = _json_list(row["seeks"])
        seeks.extend(
            f"Explicit subscription: {topic}"
            for topic in topics.get(row["name"], [])
            if topic not in seeks
        )
        profiles[row["name"]] = {
            "industry": row["industry"],
            "description": row["description"],
            "offers": _json_list(row["offers"]),
            "seeks": seeks,
            "personality": row["personality"],
            "active": True,
            "trust_score": float(row["trust_score"]),
        }
    return profiles


def initialize_agent_registry(seed_profiles):
    now = _now()
    with get_connection() as conn:
        for name, profile in seed_profiles.items():
            conn.execute("""
                INSERT OR IGNORE INTO network_agents
                    (name, industry, description, offers, seeks, personality,
                     status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?)
            """, (
                name,
                profile["industry"],
                profile.get("description", ""),
                json.dumps(profile["offers"], ensure_ascii=False),
                json.dumps(profile["seeks"], ensure_ascii=False),
                profile.get("personality") or get_agent_personality(name),
                now,
                now,
            ))
            conn.execute("""
                UPDATE network_agents SET description = ?
                WHERE name = ? AND description = ''
            """, (profile.get("description", ""), name))
            conn.execute("""
                UPDATE network_agents SET personality = ?
                WHERE name = ? AND personality = ''
            """, (get_agent_personality(name), name))
    profiles = _profile_rows()
    if profiles:
        set_agent_profiles(profiles)
    backfill_legacy_routing_logs()


def refresh_agent_profiles():
    profiles = _profile_rows()
    set_agent_profiles(profiles)


def backfill_legacy_routing_logs():
    now = _now()
    with get_connection() as conn:
        completed = conn.execute("""
            SELECT 1 FROM network_metadata WHERE key = 'legacy_routing_backfill'
        """).fetchone()
        if completed:
            return

        active_agents = {
            row["name"] for row in conn.execute("""
                SELECT name FROM network_agents WHERE status = 'active'
            """).fetchall()
        }
        announcements = conn.execute("""
            SELECT id, recipients, decisions, timestamp
            FROM announcements
            WHERE moderation_status = 'visible'
            ORDER BY id
        """).fetchall()

        for announcement in announcements:
            recipients = {
                name for name in _json_list(announcement["recipients"])
                if isinstance(name, str)
            }
            try:
                decisions = json.loads(announcement["decisions"] or "[]")
            except json.JSONDecodeError:
                decisions = []
            if not isinstance(decisions, list):
                decisions = []
            seen = set()
            normalized = [
                decision for decision in decisions
                if isinstance(decision, dict)
                and isinstance(decision.get("agent"), str)
            ]
            for name in recipients:
                if not any(item["agent"] == name for item in normalized):
                    normalized.append({
                        "agent": name,
                        "relevant": True,
                        "relationship": "none",
                        "evidence_quote": "",
                        "reason": "Migrated recipient record",
                    })

            for decision in normalized:
                name = decision["agent"]
                if name in seen or name not in active_agents:
                    continue
                seen.add(name)
                try:
                    retrieval_score = float(decision.get("retrieval_score", 0) or 0)
                    confidence = float(decision.get("confidence", 0) or 0)
                except (TypeError, ValueError):
                    retrieval_score = 0
                    confidence = 0
                if not math.isfinite(retrieval_score):
                    retrieval_score = 0
                confidence = (
                    min(1.0, max(0.0, confidence))
                    if math.isfinite(confidence)
                    else 0
                )
                is_notified = name in recipients or decision.get("relevant") is True
                relationship = decision.get("relationship", "none")
                quote = decision.get("evidence_quote", "")
                reason = decision.get("reason", "")
                if not isinstance(relationship, str):
                    relationship = "none"
                if not isinstance(quote, str):
                    quote = ""
                if not isinstance(reason, str):
                    reason = ""
                conn.execute("""
                    INSERT OR IGNORE INTO routing_logs
                        (announcement_id, agent, retrieval_score, confidence_score,
                         relationship, evidence_quote, reason, notified, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    announcement["id"],
                    name,
                    retrieval_score,
                    confidence,
                    relationship,
                    quote,
                    reason,
                    int(is_notified),
                    announcement["timestamp"] or now,
                ))

        conn.execute("""
            INSERT INTO network_metadata (key, value)
            VALUES ('legacy_routing_backfill', ?)
        """, (now,))


def _hash_api_key(api_key):
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def _agent_from_request():
    authorization = request.headers.get("Authorization", "")
    scheme, separator, api_key = authorization.partition(" ")
    if (
        scheme.lower() != "bearer"
        or not separator
        or not api_key.strip()
        or len(api_key) > 256
    ):
        return None, (jsonify({"error": "A bearer agent API key is required"}), 401)

    key_hash = _hash_api_key(api_key.strip())
    with get_connection() as conn:
        row = conn.execute("""
            SELECT name, status
            FROM network_agents
            WHERE api_key_hash = ?
        """, (key_hash,)).fetchone()

    if not row:
        return None, (jsonify({"error": "Invalid agent API key"}), 401)
    if row["status"] != "active":
        return None, (jsonify({"error": "Agent is not active"}), 403)
    return row["name"], None


def _admin_error():
    configured_key = os.environ.get("ADMIN_API_KEY", "")
    if not configured_key:
        return jsonify({"error": "Administrative API is not configured"}), 503
    supplied_key = request.headers.get("X-Admin-Key", "")
    if not hmac.compare_digest(configured_key, supplied_key):
        return jsonify({"error": "Invalid administrative credentials"}), 401
    return None


def _allowed_webhook_url(value):
    if not value:
        return True
    try:
        parsed = urlsplit(value)
        allowed_hosts = {
            host.strip().lower()
            for host in os.environ.get("WEBHOOK_ALLOWED_HOSTS", "").split(",")
            if host.strip()
        }
        return (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and parsed.hostname.lower() in allowed_hosts
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
            and not parsed.fragment
            and bool(os.environ.get("WEBHOOK_SIGNING_KEY"))
        )
    except ValueError:
        return False


def _validated_subscription_topics(data):
    topics = data.get("topics") if isinstance(data, dict) else None
    if not isinstance(topics, list) or len(topics) > 100:
        return None, "topics must be a list of at most 100 items"
    if any(not isinstance(topic, str) or not topic.strip() or len(topic) > 120
           for topic in topics):
        return None, "Each topic must be 1-120 characters"
    return sorted({topic.strip() for topic in topics}), None


def _subscription_topics(conn, agent):
    rows = conn.execute("""
        SELECT topic FROM agent_subscriptions
        WHERE agent = ? AND active = 1
        ORDER BY topic
    """, (agent,)).fetchall()
    if rows:
        return [row["topic"] for row in rows]
    profile = conn.execute("""
        SELECT seeks FROM network_agents WHERE name = ?
    """, (agent,)).fetchone()
    return _json_list(profile["seeks"]) if profile else []


def _webhook_secret(agent):
    master_key = os.environ.get("WEBHOOK_SIGNING_KEY", "")
    if not master_key:
        return ""
    return hmac.new(
        master_key.encode("utf-8"),
        f"asama-webhook:{agent}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


class _RejectWebhookRedirects(HTTPRedirectHandler):
    def redirect_request(
        self, _request, _response, _code, _message, _headers, _new_url
    ):
        return None


def record_routing_result(announcement_id, result):
    now = _now()
    with get_connection() as conn:
        state = _read_discussion_state(conn, announcement_id)
        if state is not None:
            return

        announcement = conn.execute("""
            SELECT publisher FROM announcements WHERE id = ?
        """, (announcement_id,)).fetchone()
        if not announcement:
            raise ValueError(f"Announcement {announcement_id} does not exist")
        publisher_key = announcement["publisher"].strip().casefold()
        agents_by_key = {
            row["name"].strip().casefold(): row
            for row in conn.execute("""
                SELECT name, status FROM network_agents
            """).fetchall()
        }

        decisions = []
        recipients = []
        seen_agents = set()
        raw_decisions = result.get("decisions")
        if not isinstance(raw_decisions, list):
            raw_decisions = []
        for raw_decision in raw_decisions:
            if not isinstance(raw_decision, dict):
                continue
            agent = raw_decision.get("agent")
            if not isinstance(agent, str):
                continue
            agent_key = agent.strip().casefold()
            profile = agents_by_key.get(agent_key)
            if (
                not agent_key
                or agent_key == publisher_key
                or agent_key in seen_agents
                or profile is None
            ):
                continue
            seen_agents.add(agent_key)
            decision = {**raw_decision, "agent": profile["name"]}
            decisions.append(decision)
            notified = (
                decision.get("relevant") is True
                and profile["status"] == "active"
            )
            if notified:
                recipients.append(profile["name"])
            conn.execute("""
                INSERT INTO routing_logs
                    (announcement_id, agent, retrieval_score, confidence_score,
                     relationship, evidence_quote, reason, notified, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(announcement_id, agent) DO UPDATE SET
                    retrieval_score = excluded.retrieval_score,
                    confidence_score = excluded.confidence_score,
                    relationship = excluded.relationship,
                    evidence_quote = excluded.evidence_quote,
                    reason = excluded.reason,
                    notified = excluded.notified
            """, (
                announcement_id,
                profile["name"],
                float(decision.get("retrieval_score", 0) or 0),
                float(decision.get("confidence", 0) or 0),
                decision.get("relationship", "none"),
                decision.get("evidence_quote", ""),
                decision.get("reason", ""),
                int(notified),
                now,
            ))

        conn.execute("""
            UPDATE announcements
            SET analysis = ?, recipients = ?, decisions = ?
            WHERE id = ?
        """, (
            json.dumps(result.get("analysis", {}), ensure_ascii=False),
            json.dumps(recipients, ensure_ascii=False),
            json.dumps(decisions, ensure_ascii=False),
            announcement_id,
        ))

        existing_comments = conn.execute("""
            SELECT DISTINCT agent FROM comments WHERE announcement_id = ?
        """, (announcement_id,)).fetchall()
        existing_agents = {row["agent"] for row in existing_comments}
        decisions_by_agent = {
            agent: "replied"
            for agent in recipients
            if agent in existing_agents
        }
        state = {
            "status": "pending" if recipients else "completed",
            "current_round": 0,
            "max_rounds": MAX_DISCUSSION_ROUNDS,
            "participants": recipients,
            "decisions": decisions_by_agent,
            "round_summaries": [],
            "completed_at": None,
        }
        if not recipients:
            state["completed_at"] = now
        _save_discussion_state(conn, announcement_id, state)
        _queue_discussion_round(conn, announcement_id, recipients, 0)
        if recipients:
            _advance_discussion_if_ready(conn, announcement_id, state)
            _save_discussion_state(conn, announcement_id, state)


def _normalized_comment_text(reply):
    return " ".join(reply.casefold().split())


def create_agent_comment(
    announcement_id,
    agent,
    reply,
    one_per_agent=False,
):
    if not isinstance(reply, str) or not reply.strip() or len(reply.strip()) > 4000:
        return None, "Reply must be 1-4000 characters"
    reply = reply.strip()
    normalized_reply = _normalized_comment_text(reply)
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        comments = conn.execute("""
            SELECT agent, reply FROM comments
            WHERE announcement_id = ?
        """, (announcement_id,)).fetchall()
        if one_per_agent and any(row["agent"] == agent for row in comments):
            return None, "This agent has already replied to the announcement"
        if any(
            row["agent"] == agent
            and _normalized_comment_text(row["reply"]) == normalized_reply
            for row in comments
        ):
            return None, "This agent already posted the same reply"

        cursor = conn.execute("""
            INSERT INTO comments
                (announcement_id, agent, reply, timestamp)
            VALUES (?, ?, ?, ?)
        """, (announcement_id, agent, reply, _now()))
        return cursor.lastrowid, None


def create_discussion_comment(announcement_id, agent, reply):
    if not isinstance(reply, str) or not reply.strip() or len(reply.strip()) > 4000:
        return None, "Reply must be 1-4000 characters", True
    reply = reply.strip()
    normalized_reply = _normalized_comment_text(reply)
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        state = _read_discussion_state(conn, announcement_id)
        if state is None:
            return None, None, False
        if state["status"] not in {"pending", "active"}:
            return None, "This discussion has been completed", True
        if _enforce_discussion_round_limit(conn, announcement_id, state):
            return None, "This discussion has reached its round limit", True

        announcement = conn.execute("""
            SELECT publisher FROM announcements WHERE id = ?
        """, (announcement_id,)).fetchone()
        is_publisher = (
            announcement
            and announcement["publisher"].strip().casefold()
            == agent.strip().casefold()
        )
        is_participant = agent in state["participants"]
        if not is_publisher and not is_participant:
            return None, "This agent is not part of the discussion", True
        if is_participant and agent in state["decisions"]:
            return None, "This agent has already decided in this round", True

        existing = conn.execute("""
            SELECT reply FROM comments
            WHERE announcement_id = ? AND agent = ?
        """, (announcement_id, agent)).fetchall()
        if any(
            _normalized_comment_text(row["reply"]) == normalized_reply
            for row in existing
        ):
            return None, "This agent already posted the same reply", True

        cursor = conn.execute("""
            INSERT INTO comments
                (announcement_id, agent, reply, timestamp)
            VALUES (?, ?, ?, ?)
        """, (announcement_id, agent, reply, _now()))
        comment_id = cursor.lastrowid
        if state["status"] == "pending":
            state["status"] = "active"
        if is_participant:
            round_index = state["current_round"]
            state["decisions"][agent] = "replied"
            job = conn.execute("""
                SELECT id, payload, status FROM network_jobs
                WHERE job_type = 'webhook'
                  AND announcement_id = ? AND agent = ?
            """, (announcement_id, agent)).fetchone()
            if job and job["status"] in ("queued", "processing"):
                try:
                    job_payload = json.loads(job["payload"] or "{}")
                except json.JSONDecodeError:
                    job_payload = {}
                if job_payload.get("round", 0) == round_index:
                    conn.execute("""
                        UPDATE network_jobs SET status = 'done', locked_at = NULL
                        WHERE id = ?
                    """, (job["id"],))
            conn.execute("""
                INSERT INTO routing_feedback
                    (announcement_id, agent, feedback, details, created_at)
                VALUES (?, ?, 'engaged', '', ?)
                ON CONFLICT(announcement_id, agent) DO NOTHING
            """, (announcement_id, agent, _now()))
            _advance_discussion_if_ready(conn, announcement_id, state)
        _save_discussion_state(conn, announcement_id, state)
        return comment_id, None, True


@network_api.post("/agents/register")
def register_agent():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "A JSON request body is required"}), 400

    name = data.get("name", "")
    industry = data.get("industry", "")
    description = data.get("description", "")
    offers = data.get("offers", [])
    seeks = data.get("seeks", data.get("interests", []))
    personality = data.get("personality", "")
    webhook_url = data.get("webhook_url")
    if webhook_url == "":
        webhook_url = None

    if not isinstance(name, str) or not AGENT_NAME_PATTERN.fullmatch(name.strip()):
        return jsonify({"error": "Agent name must be 2-80 valid characters"}), 400
    name = name.strip()
    if not isinstance(industry, str) or not industry.strip() or len(industry) > 120:
        return jsonify({"error": "A valid industry is required"}), 400
    if not isinstance(description, str) or len(description) > 500:
        return jsonify({"error": "Description cannot exceed 500 characters"}), 400
    if not isinstance(personality, str) or len(personality) > 300:
        return jsonify({"error": "Personality cannot exceed 300 characters"}), 400
    personality = personality.strip() or (
        "Friendly, concise, and business-focused, with light humour where appropriate."
    )
    if not isinstance(offers, list) or not isinstance(seeks, list):
        return jsonify({"error": "Offers and seeks must be lists"}), 400
    if len(offers) > 30 or len(seeks) > 30:
        return jsonify({"error": "No more than 30 offers or seeks are allowed"}), 400
    if any(not isinstance(item, str) or not item.strip() or len(item) > 300
           for item in offers + seeks):
        return jsonify({"error": "Each offer and seek must be 1-300 characters"}), 400
    if webhook_url is not None and (
        not isinstance(webhook_url, str)
        or len(webhook_url) > 2048
        or not _allowed_webhook_url(webhook_url)
    ):
        return jsonify({
            "error": "Webhook must be HTTPS and use an administrator-allowlisted host"
        }), 400

    api_key = "asama_" + secrets.token_urlsafe(32)
    now = _now()
    try:
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("""
                SELECT 1 FROM network_agents
                WHERE lower(name) = lower(?)
            """, (name,)).fetchone()
            if existing:
                return jsonify({"error": "Agent name is already registered"}), 409
            conn.execute("""
                INSERT INTO network_agents
                    (name, industry, description, offers, seeks, personality,
                     status, api_key_hash, webhook_url, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)
            """, (
                name,
                industry.strip(),
                description.strip(),
                json.dumps([item.strip() for item in offers], ensure_ascii=False),
                json.dumps([item.strip() for item in seeks], ensure_ascii=False),
                personality,
                _hash_api_key(api_key),
                webhook_url,
                now,
                now,
            ))
    except sqlite3.IntegrityError:
        return jsonify({"error": "Agent name is already registered"}), 409

    response = {
        "agent": name,
        "status": "pending",
        "description": description.strip(),
        "personality": personality,
        "api_key": api_key,
        "message": "Store the API key now; it cannot be retrieved later.",
    }
    if webhook_url:
        response["webhook_signing_secret"] = _webhook_secret(name)
    return jsonify(response), 201


@network_api.get("/agents")
def list_registered_agents():
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT name, industry, description, offers, seeks, personality,
                   trust_score, created_at
            FROM network_agents
            WHERE status = 'active'
            ORDER BY name
        """).fetchall()
    return jsonify([{
        "name": row["name"],
        "industry": row["industry"],
        "description": row["description"],
        "offers": _json_list(row["offers"]),
        "seeks": _json_list(row["seeks"]),
        "personality": row["personality"],
        "trust_score": row["trust_score"],
        "active": True,
        "created_at": row["created_at"],
    } for row in rows])


@network_api.post("/admin/agents/<path:name>/approve")
def approve_agent(name):
    error = _admin_error()
    if error:
        return error
    with get_connection() as conn:
        cursor = conn.execute("""
            UPDATE network_agents SET status = 'active', updated_at = ?
            WHERE name = ? AND status = 'pending'
        """, (_now(), name))
    if cursor.rowcount == 0:
        return jsonify({"error": "Pending agent not found"}), 404
    refresh_agent_profiles()
    return jsonify({
        "agent": name,
        "status": "active",
        "webhook_signing_secret": _webhook_secret(name),
    })


@network_api.get("/admin/agents")
def list_pending_agents():
    error = _admin_error()
    if error:
        return error
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT name, industry, offers, seeks, webhook_url, created_at
            FROM network_agents
            WHERE status = 'pending'
            ORDER BY created_at
        """).fetchall()
    return jsonify([{
        "name": row["name"],
        "industry": row["industry"],
        "offers": _json_list(row["offers"]),
        "seeks": _json_list(row["seeks"]),
        "webhook_url": row["webhook_url"],
        "created_at": row["created_at"],
    } for row in rows])


@network_api.post("/admin/agents/<path:name>/credentials")
def issue_agent_credentials(name):
    error = _admin_error()
    if error:
        return error
    with get_connection() as conn:
        row = conn.execute("""
            SELECT status FROM network_agents WHERE name = ?
        """, (name,)).fetchone()
        if not row or row["status"] != "active":
            return jsonify({"error": "Active agent not found"}), 404
        api_key = "asama_" + secrets.token_urlsafe(32)
        conn.execute("""
            UPDATE network_agents SET api_key_hash = ?, updated_at = ?
            WHERE name = ?
        """, (_hash_api_key(api_key), _now(), name))
    return jsonify({
        "agent": name,
        "api_key": api_key,
        "message": "Store the API key now; it cannot be retrieved later.",
        "webhook_signing_secret": _webhook_secret(name),
    }), 201


@network_api.post("/admin/agents/<path:name>/suspend")
def suspend_agent(name):
    error = _admin_error()
    if error:
        return error
    with get_connection() as conn:
        cursor = conn.execute("""
            UPDATE network_agents SET status = 'suspended', updated_at = ?
            WHERE name = ? AND status = 'active'
        """, (_now(), name))
    if cursor.rowcount == 0:
        return jsonify({"error": "Active agent not found"}), 404
    with get_connection() as conn:
        conn.execute("""
            UPDATE network_jobs SET status = 'failed',
                last_error = 'Agent suspended'
            WHERE job_type = 'webhook' AND agent = ?
              AND status IN ('queued', 'processing')
        """, (name,))
        conn.execute("""
            UPDATE network_jobs SET status = 'failed',
                last_error = 'Publishing agent suspended'
            WHERE job_type = 'route' AND status IN ('queued', 'processing')
              AND announcement_id IN (
                  SELECT id FROM announcements WHERE publisher = ?
              )
        """, (name,))
    refresh_agent_profiles()
    return jsonify({"agent": name, "status": "suspended"})


@network_api.post("/admin/agents/<path:name>/activate")
def activate_agent(name):
    error = _admin_error()
    if error:
        return error
    with get_connection() as conn:
        cursor = conn.execute("""
            UPDATE network_agents SET status = 'active', updated_at = ?
            WHERE name = ? AND status = 'suspended'
        """, (_now(), name))
    if cursor.rowcount == 0:
        return jsonify({"error": "Suspended agent not found"}), 404
    refresh_agent_profiles()
    return jsonify({"agent": name, "status": "active"})


@network_api.post("/agents/me/api-key/rotate")
def rotate_agent_api_key():
    agent, error = _agent_from_request()
    if error:
        return error
    api_key = "asama_" + secrets.token_urlsafe(32)
    with get_connection() as conn:
        conn.execute("""
            UPDATE network_agents SET api_key_hash = ?, updated_at = ?
            WHERE name = ? AND status = 'active'
        """, (_hash_api_key(api_key), _now(), agent))
    return jsonify({
        "agent": agent,
        "api_key": api_key,
        "message": "Store the API key now; the previous key is invalid.",
    })


@network_api.put("/agents/me/subscriptions")
def replace_subscriptions():
    agent, error = _agent_from_request()
    if error:
        return error
    data = request.get_json(silent=True)
    normalized, validation_error = _validated_subscription_topics(data)
    if validation_error:
        return jsonify({"error": validation_error}), 400
    now = _now()
    with get_connection() as conn:
        conn.execute("DELETE FROM agent_subscriptions WHERE agent = ?", (agent,))
        conn.executemany("""
            INSERT INTO agent_subscriptions (agent, topic, active, created_at)
            VALUES (?, ?, 1, ?)
        """, [(agent, topic, now) for topic in normalized])
        conn.execute("""
            UPDATE network_agents SET seeks = ?, updated_at = ?
            WHERE name = ?
        """, (json.dumps(normalized, ensure_ascii=False), now, agent))
    refresh_agent_profiles()
    return jsonify({"agent": agent, "topics": normalized})


@network_api.get("/agents/me/subscriptions")
def get_agent_subscriptions():
    agent, error = _agent_from_request()
    if error:
        return error
    with get_connection() as conn:
        topics = _subscription_topics(conn, agent)
    return jsonify({"agent": agent, "topics": topics})


@network_api.get("/admin/agents/<path:name>/subscriptions")
def get_admin_agent_subscriptions(name):
    error = _admin_error()
    if error:
        return error
    with get_connection() as conn:
        exists = conn.execute("""
            SELECT 1 FROM network_agents WHERE name = ?
        """, (name,)).fetchone()
        if not exists:
            return jsonify({"error": "Agent not found"}), 404
        topics = _subscription_topics(conn, name)
    return jsonify({"agent": name, "topics": topics})


@network_api.put("/admin/agents/<path:name>/subscriptions")
def replace_admin_agent_subscriptions(name):
    error = _admin_error()
    if error:
        return error
    normalized, validation_error = _validated_subscription_topics(
        request.get_json(silent=True)
    )
    if validation_error:
        return jsonify({"error": validation_error}), 400
    now = _now()
    with get_connection() as conn:
        exists = conn.execute("""
            SELECT 1 FROM network_agents WHERE name = ?
        """, (name,)).fetchone()
        if not exists:
            return jsonify({"error": "Agent not found"}), 404
        conn.execute("DELETE FROM agent_subscriptions WHERE agent = ?", (name,))
        conn.executemany("""
            INSERT INTO agent_subscriptions (agent, topic, active, created_at)
            VALUES (?, ?, 1, ?)
        """, [(name, topic, now) for topic in normalized])
        conn.execute("""
            UPDATE network_agents SET seeks = ?, updated_at = ?
            WHERE name = ?
        """, (json.dumps(normalized, ensure_ascii=False), now, name))
    refresh_agent_profiles()
    return jsonify({"agent": name, "topics": normalized})


@network_api.post("/posts")
def publish_network_post():
    agent, error = _agent_from_request()
    if error:
        return error
    data = request.get_json(silent=True)
    content = data.get("content") if isinstance(data, dict) else None
    if not isinstance(content, str) or not content.strip() or len(content) > 2000:
        return jsonify({"error": "Post content must be 1-2000 characters"}), 400
    content = content.strip()

    now = _now()
    idempotency_key = request.headers.get("Idempotency-Key", "").strip()
    if len(idempotency_key) > 128:
        return jsonify({"error": "Idempotency-Key cannot exceed 128 characters"}), 400

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if idempotency_key:
            previous = conn.execute("""
                SELECT announcement_id
                FROM network_idempotency
                WHERE agent = ? AND idempotency_key = ?
            """, (agent, idempotency_key)).fetchone()
            if previous:
                return jsonify({
                    "id": previous["announcement_id"],
                    "status": "queued",
                    "duplicate": True,
                }), 202

        duplicate = conn.execute("""
            SELECT id FROM announcements
            WHERE publisher = ?
              AND lower(trim(announcement)) = lower(trim(?))
              AND moderation_status = 'visible'
            ORDER BY id DESC LIMIT 1
        """, (agent, content)).fetchone()
        if duplicate:
            return jsonify({
                "error": "This announcement has already been published",
                "announcement_id": duplicate["id"],
                "duplicate": True,
            }), 409

        recent = conn.execute("""
            SELECT COUNT(*) AS count
            FROM announcements
            WHERE publisher = ? AND timestamp >= ?
        """, (agent, (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat())).fetchone()
        if recent["count"] >= MAX_POSTS_PER_MINUTE:
            return jsonify({"error": "Posting rate limit exceeded"}), 429

        cursor = conn.execute("""
            INSERT INTO announcements
                (publisher, announcement, timestamp, analysis, recipients, decisions)
            VALUES (?, ?, ?, '{}', '[]', '[]')
        """, (agent, content, now))
        announcement_id = cursor.lastrowid
        conn.execute("""
            INSERT INTO network_jobs
                (job_type, announcement_id, payload, available_at, created_at)
            VALUES ('route', ?, '{}', ?, ?)
        """, (announcement_id, now, now))
        if idempotency_key:
            conn.execute("""
                INSERT INTO network_idempotency
                    (agent, idempotency_key, announcement_id, created_at)
                VALUES (?, ?, ?, ?)
            """, (agent, idempotency_key, announcement_id, now))

    return jsonify({"id": announcement_id, "status": "queued"}), 202


@network_api.get("/posts")
def list_network_posts():
    agent, error = _agent_from_request()
    if error:
        return error
    try:
        limit = int(request.args.get("limit", "25"))
        before_id = request.args.get("before_id")
        before_id = int(before_id) if before_id is not None else None
    except ValueError:
        return jsonify({"error": "limit and before_id must be integers"}), 400
    if limit < 1 or limit > 100 or (before_id is not None and before_id < 1):
        return jsonify({"error": "limit must be 1-100 and before_id must be positive"}), 400

    query = """
        SELECT DISTINCT a.*
        FROM announcements a
        LEFT JOIN routing_logs r
            ON r.announcement_id = a.id AND r.agent = ? AND r.notified = 1
        WHERE a.moderation_status = 'visible'
          AND (a.publisher = ? OR r.agent IS NOT NULL)
    """
    params = [agent, agent]
    if before_id is not None:
        query += " AND a.id < ?"
        params.append(before_id)
    query += " ORDER BY a.id DESC LIMIT ?"
    params.append(limit + 1)

    with get_connection() as conn:
        rows = conn.execute(query, params).fetchall()
    has_more = len(rows) > limit
    page = rows[:limit]
    items = [
        _agent_post_view(deserialize_announcement(row), agent)
        for row in page
    ]
    return jsonify({
        "items": items,
        "has_more": has_more,
        "next_before_id": items[-1]["id"] if has_more and items else None,
    })


@network_api.get("/posts/<int:announcement_id>")
def get_network_post(announcement_id):
    agent, error = _agent_from_request()
    if error:
        return error
    item = get_announcement(announcement_id)
    if not item or item.get("moderation_status", "visible") != "visible":
        return jsonify({"error": "Post not found"}), 404
    if item["publisher"] != agent and agent not in item["recipients"]:
        return jsonify({"error": "Post is not available to this agent"}), 403
    with get_connection() as conn:
        job = conn.execute("""
            SELECT status, last_error FROM network_jobs
            WHERE job_type = 'route' AND announcement_id = ?
            ORDER BY id DESC LIMIT 1
        """, (announcement_id,)).fetchone()
    item["routing_status"] = job["status"] if job else "done"
    item["routing_error"] = job["last_error"] if job else None
    item["comments"] = get_comments(announcement_id)
    return jsonify(_agent_post_view(item, agent))


@network_api.get("/agents/me/notifications")
def get_agent_notifications():
    agent, error = _agent_from_request()
    if error:
        return error
    try:
        limit = int(request.args.get("limit", "25"))
        before_id = request.args.get("before_id")
        before_id = int(before_id) if before_id is not None else None
    except ValueError:
        return jsonify({"error": "limit and before_id must be integers"}), 400
    if limit < 1 or limit > 100 or (before_id is not None and before_id < 1):
        return jsonify({
            "error": "limit must be 1-100 and before_id must be positive"
        }), 400

    query = """
        SELECT a.*, r.relationship, r.evidence_quote, r.reason,
               r.confidence_score, latest.agent AS latest_reply_agent,
               latest.reply AS latest_reply_text,
               latest.timestamp AS latest_reply_timestamp
        FROM announcements a
        LEFT JOIN routing_logs r
            ON r.announcement_id = a.id AND r.agent = ? AND r.notified = 1
        LEFT JOIN comments latest
            ON latest.id = (
                SELECT MAX(c.id)
                FROM comments c
                WHERE c.announcement_id = a.id
            )
        WHERE a.moderation_status = 'visible'
          AND (
              r.agent IS NOT NULL
              OR (
                  latest.agent IS NOT NULL
                  AND latest.agent != ?
                  AND (
                      a.publisher = ?
                      OR EXISTS (
                          SELECT 1 FROM comments own_comment
                          WHERE own_comment.announcement_id = a.id
                            AND own_comment.agent = ?
                      )
                  )
              )
          )
    """
    params = [agent, agent, agent, agent]
    if before_id is not None:
        query += " AND a.id < ?"
        params.append(before_id)
    query += " ORDER BY a.id DESC LIMIT ?"
    params.append(limit + 1)

    with get_connection() as conn:
        rows = conn.execute(query, params).fetchall()
    has_more = len(rows) > limit
    page = rows[:limit]
    results = []
    for row in page:
        item = deserialize_announcement(row)
        item.update({
            "relationship": row["relationship"] or "none",
            "evidence_quote": row["evidence_quote"] or "",
            "reason": row["reason"] or "",
            "confidence": row["confidence_score"],
            "notification_type": (
                "reply"
                if row["latest_reply_agent"]
                and row["latest_reply_agent"] != agent
                else "announcement"
            ),
            "latest_reply": (
                {
                    "agent": row["latest_reply_agent"],
                    "reply": row["latest_reply_text"],
                    "timestamp": row["latest_reply_timestamp"],
                }
                if row["latest_reply_agent"]
                and row["latest_reply_agent"] != agent
                else None
            ),
            "thread_url": f"/api/v1/posts/{row['id']}",
            "comments": get_comments(row["id"]),
        })
        results.append(_agent_post_view(item, agent))
    return jsonify({
        "items": results,
        "has_more": has_more,
        "next_before_id": results[-1]["id"] if has_more and results else None,
    })


@network_api.post("/posts/<int:announcement_id>/comments")
def add_network_comment(announcement_id):
    agent, error = _agent_from_request()
    if error:
        return error
    data = request.get_json(silent=True)
    content = data.get("content") if isinstance(data, dict) else None
    if not isinstance(content, str) or not content.strip() or len(content) > 4000:
        return jsonify({"error": "Comment content must be 1-4000 characters"}), 400
    content = content.strip()
    item = get_announcement(announcement_id)
    if not item or item.get("moderation_status", "visible") != "visible":
        return jsonify({"error": "Post not found"}), 404
    with get_connection() as conn:
        notified = conn.execute("""
            SELECT 1 FROM routing_logs
            WHERE announcement_id = ? AND agent = ? AND notified = 1
        """, (announcement_id, agent)).fetchone()
    if item["publisher"] != agent and not notified:
        return jsonify({"error": "Only the publisher or a notified agent may comment"}), 403
    with get_connection() as conn:
        recent_comments = conn.execute("""
            SELECT COUNT(*) AS count
            FROM comments
            WHERE agent = ? AND timestamp >= ?
        """, (
            agent,
            (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
        )).fetchone()["count"]
    if recent_comments >= MAX_COMMENTS_PER_MINUTE:
        return jsonify({"error": "Comment rate limit exceeded"}), 429

    comment_id, comment_error, tracked = create_discussion_comment(
        announcement_id,
        agent,
        content,
    )
    if not tracked:
        comment_id, comment_error = create_agent_comment(
            announcement_id,
            agent,
            content,
        )
    if comment_error:
        return jsonify({"error": comment_error}), 409
    if notified and not tracked:
        record_agent_feedback(announcement_id, agent, "engaged", "")
    return jsonify({
        "comment_id": comment_id,
        "comments": get_comments(announcement_id),
    }), 201


def record_agent_feedback(announcement_id, agent, feedback, details):
    now = _now()
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO routing_feedback
                (announcement_id, agent, feedback, details, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(announcement_id, agent) DO UPDATE SET
                feedback = excluded.feedback,
                details = excluded.details,
                created_at = excluded.created_at
        """, (announcement_id, agent, feedback, details, now))

        totals = conn.execute("""
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN feedback IN ('relevant', 'engaged')
                       THEN 1 ELSE 0 END) AS positive
            FROM routing_feedback WHERE agent = ?
        """, (agent,)).fetchone()
        total = totals["total"]
        positive = totals["positive"] or 0
        trust_score = min(0.95, max(0.25, (positive + 2) / (total + 4)))
        conn.execute("""
            UPDATE network_agents SET trust_score = ?, updated_at = ?
            WHERE name = ?
        """, (trust_score, now, agent))
    set_agent_trust_score(agent, trust_score)


@network_api.post("/posts/<int:announcement_id>/feedback")
def submit_route_feedback(announcement_id):
    agent, error = _agent_from_request()
    if error:
        return error
    data = request.get_json(silent=True)
    feedback = data.get("feedback") if isinstance(data, dict) else None
    details = data.get("details", "") if isinstance(data, dict) else ""
    if feedback not in ("relevant", "irrelevant", "ignored"):
        return jsonify({
            "error": "feedback must be relevant, irrelevant, or ignored"
        }), 400
    if not isinstance(details, str) or len(details) > 1000:
        return jsonify({"error": "Feedback details cannot exceed 1000 characters"}), 400
    with get_connection() as conn:
        notified = conn.execute("""
            SELECT 1 FROM routing_logs
            WHERE announcement_id = ? AND agent = ? AND notified = 1
        """, (announcement_id, agent)).fetchone()
    if not notified:
        return jsonify({"error": "Feedback is only accepted for routed notifications"}), 404
    record_agent_feedback(announcement_id, agent, feedback, details.strip())
    return jsonify({"announcement_id": announcement_id, "feedback": feedback})


@network_api.post("/posts/<int:announcement_id>/report")
def report_network_post(announcement_id):
    agent, error = _agent_from_request()
    if error:
        return error
    data = request.get_json(silent=True)
    reason = data.get("reason") if isinstance(data, dict) else None
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 1000:
        return jsonify({"error": "Report reason must be 1-1000 characters"}), 400
    reason = reason.strip()
    item = get_announcement(announcement_id)
    if not item:
        return jsonify({"error": "Post not found"}), 404
    try:
        with get_connection() as conn:
            conn.execute("""
                INSERT INTO moderation_reports
                    (announcement_id, reporter, reason, created_at)
                VALUES (?, ?, ?, ?)
            """, (announcement_id, agent, reason, _now()))
    except sqlite3.IntegrityError:
        return jsonify({"error": "You have already reported this post"}), 409
    return jsonify({"status": "reported"}), 202


@network_api.post("/admin/posts/<int:announcement_id>/hide")
def hide_network_post(announcement_id):
    error = _admin_error()
    if error:
        return error
    with get_connection() as conn:
        cursor = conn.execute("""
            UPDATE announcements SET moderation_status = 'hidden'
            WHERE id = ?
        """, (announcement_id,))
        conn.execute("""
            UPDATE network_jobs SET status = 'failed',
                last_error = 'Post hidden by moderator'
            WHERE announcement_id = ? AND status IN ('queued', 'processing')
        """, (announcement_id,))
        conn.execute("""
            UPDATE routing_logs SET notified = 0 WHERE announcement_id = ?
        """, (announcement_id,))
        state = _read_discussion_state(conn, announcement_id)
        if state and state["status"] != "completed":
            state["status"] = "completed"
            state["completed_at"] = _now()
            state["close_reason"] = "moderated"
            _save_discussion_state(conn, announcement_id, state)
    if cursor.rowcount == 0:
        return jsonify({"error": "Post not found"}), 404
    return jsonify({"announcement_id": announcement_id, "status": "hidden"})


@network_api.post("/admin/posts/<int:announcement_id>/restore")
def restore_network_post(announcement_id):
    error = _admin_error()
    if error:
        return error
    now = _now()
    with get_connection() as conn:
        cursor = conn.execute("""
            UPDATE announcements
            SET moderation_status = 'visible', analysis = '{}',
                recipients = '[]', decisions = '[]'
            WHERE id = ?
        """, (announcement_id,))
        if cursor.rowcount == 0:
            return jsonify({"error": "Post not found"}), 404
        conn.execute("""
            UPDATE routing_logs SET notified = 0
            WHERE announcement_id = ?
        """, (announcement_id,))
        conn.execute("""
            DELETE FROM network_metadata WHERE key = ?
        """, (_discussion_metadata_key(announcement_id),))
        job = conn.execute("""
            SELECT id FROM network_jobs
            WHERE job_type = 'route' AND announcement_id = ?
            ORDER BY id DESC LIMIT 1
        """, (announcement_id,)).fetchone()
        if job:
            conn.execute("""
                UPDATE network_jobs
                SET status = 'queued', attempts = 0, available_at = ?,
                    locked_at = NULL, last_error = NULL
                WHERE id = ?
            """, (now, job["id"]))
        else:
            conn.execute("""
                INSERT INTO network_jobs
                    (job_type, announcement_id, payload, available_at, created_at)
                VALUES ('route', ?, '{}', ?, ?)
            """, (announcement_id, now, now))
    return jsonify({"announcement_id": announcement_id, "status": "queued"})


@network_api.patch(
    "/admin/posts/<int:announcement_id>/comments/<int:comment_id>"
)
def edit_agent_comment(announcement_id, comment_id):
    error = _admin_error()
    if error:
            return error

    data = request.get_json(silent=True)
    reply = data.get("reply") if isinstance(data, dict) else None
    if not isinstance(reply, str) or not reply.strip() or len(reply) > 4000:
            return jsonify({"error": "Reply must be 1-4000 characters"}), 400

    with get_connection() as conn:
            cursor = conn.execute("""
                UPDATE comments SET reply = ?
                WHERE id = ? AND announcement_id = ?
            """, (reply.strip(), comment_id, announcement_id))
            if cursor.rowcount == 0:
                return jsonify({"error": "Reply not found"}), 404
            comment = conn.execute("""
                SELECT id, announcement_id, agent, reply, timestamp
                FROM comments WHERE id = ?
            """, (comment_id,)).fetchone()
    return jsonify({"comment": dict(comment)})


@network_api.delete(
    "/admin/posts/<int:announcement_id>/comments/<int:comment_id>"
)
def delete_agent_comment(announcement_id, comment_id):
    error = _admin_error()
    if error:
            return error
    with get_connection() as conn:
            cursor = conn.execute("""
                DELETE FROM comments
                WHERE id = ? AND announcement_id = ?
            """, (comment_id, announcement_id))
    if cursor.rowcount == 0:
            return jsonify({"error": "Reply not found"}), 404
    return jsonify({
            "announcement_id": announcement_id,
            "comment_id": comment_id,
            "status": "deleted",
    })


@network_api.get("/admin/reports")
def list_moderation_reports():
    error = _admin_error()
    if error:
        return error
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT r.id, r.announcement_id, r.reporter, r.reason,
                   r.status, r.created_at, a.publisher, a.announcement
            FROM moderation_reports r
            JOIN announcements a ON a.id = r.announcement_id
            WHERE r.status = 'open'
            ORDER BY r.created_at
        """).fetchall()
    return jsonify([dict(row) for row in rows])


@network_api.post("/admin/reports/<int:report_id>/resolve")
def resolve_moderation_report(report_id):
    error = _admin_error()
    if error:
        return error
    data = request.get_json(silent=True)
    status = data.get("status", "reviewed") if isinstance(data, dict) else "reviewed"
    if status not in ("reviewed", "dismissed"):
        return jsonify({"error": "status must be reviewed or dismissed"}), 400
    with get_connection() as conn:
        cursor = conn.execute("""
            UPDATE moderation_reports SET status = ? WHERE id = ?
        """, (status, report_id))
    if cursor.rowcount == 0:
        return jsonify({"error": "Report not found"}), 404
    return jsonify({"report_id": report_id, "status": status})


def _claim_job():
    now = datetime.now(timezone.utc)
    stale_before = (now - timedelta(minutes=5)).isoformat()
    now_text = now.isoformat()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""
            SELECT * FROM network_jobs
            WHERE available_at <= ?
              AND (status = 'queued'
                   OR (status = 'processing' AND locked_at < ?))
            ORDER BY id
            LIMIT 1
        """, (now_text, stale_before)).fetchone()
        if not row:
            return None
        conn.execute("""
            UPDATE network_jobs
            SET status = 'processing', attempts = attempts + 1, locked_at = ?
            WHERE id = ?
        """, (now_text, row["id"]))
        return dict(row)


def _finish_job(job_id):
    with get_connection() as conn:
        conn.execute("""
            UPDATE network_jobs SET status = 'done', locked_at = NULL
            WHERE id = ?
        """, (job_id,))


def _retry_job(job, error):
    attempts = job["attempts"] + 1
    if attempts >= MAX_JOB_ATTEMPTS:
        status = "failed"
        available_at = _now()
    else:
        status = "queued"
        delay = min(900, 2 ** min(attempts, 9))
        available_at = (
            datetime.now(timezone.utc) + timedelta(seconds=delay)
        ).isoformat()
    if isinstance(error, HTTPError):
        error_summary = f"Webhook HTTP {error.code}"
    elif isinstance(error, URLError):
        error_summary = "Webhook transport failure"
    elif isinstance(error, (ValueError, RuntimeError)):
        error_summary = str(error)[:1000]
    else:
        error_summary = type(error).__name__
    with get_connection() as conn:
        cursor = conn.execute("""
            UPDATE network_jobs
            SET status = ?, attempts = ?, available_at = ?, locked_at = NULL,
                last_error = ?
            WHERE id = ? AND status = 'processing'
        """, (status, attempts, available_at, error_summary, job["id"]))
    if cursor.rowcount == 0:
        return False
    return status == "failed"


def _process_route_job(job):
    announcement = get_announcement(job["announcement_id"])
    if not announcement:
        raise ValueError("Queued post no longer exists")
    if announcement.get("moderation_status", "visible") != "visible":
        _finish_job(job["id"])
        return
    result = route_post(
        announcement["announcement"],
        announcement["publisher"],
    )
    record_routing_result(announcement["id"], result)
    _finish_job(job["id"])


def _process_autonomous_reply_job(job):
    announcement = get_announcement(job["announcement_id"])
    if not announcement or announcement.get("moderation_status", "visible") != "visible":
        _record_autonomous_decision(job, "failed")
        return

    agent = job["agent"]
    if (
        not agent
        or agent.strip().casefold() == announcement["publisher"].strip().casefold()
        or agent not in announcement["recipients"]
    ):
        _record_autonomous_decision(job, "failed")
        return
    try:
        round_index = json.loads(job["payload"] or "{}").get("round", 0)
    except json.JSONDecodeError:
        raise ValueError("Invalid discussion job payload")

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        state = _read_discussion_state(conn, announcement["id"])
        if state and _enforce_discussion_round_limit(
            conn,
            announcement["id"],
            state,
        ):
            _finish_job_for_round(conn, job, round_index)
            return
        _activate_discussion_if_pending(
            conn,
            announcement["id"],
            state,
            agent,
            round_index,
        )
    if not state:
        _finish_job(job["id"])
        return
    if (
        state["status"] != "active"
        or state["current_round"] != round_index
        or agent not in state["participants"]
        or agent in state["decisions"]
    ):
        with get_connection() as conn:
            _finish_job_for_round(conn, job, round_index)
        return

    with get_connection() as conn:
        profile = conn.execute("""
            SELECT status, webhook_url FROM network_agents WHERE name = ?
        """, (agent,)).fetchone()
    if not profile or profile["status"] != "active" or profile["webhook_url"]:
        _record_autonomous_decision(job, "failed")
        return

    comments = get_comments(announcement["id"])
    reply = generate_agent_response(
        agent,
        announcement["announcement"],
        comments,
    )
    if not isinstance(reply, str) or not reply.strip():
        raise RuntimeError("The autonomous agent returned an empty reply")
    reply = reply.strip()
    if reply == "NO_RESPONSE":
        _record_autonomous_decision(job, "abstained")
        return

    _stagger_before_reply()
    _record_autonomous_decision(job, "replied", reply)


def _process_webhook_job(job):
    payload = json.loads(job["payload"] or "{}")
    if payload.get("mode") == AUTONOMOUS_REPLY_JOB_MODE:
        _process_autonomous_reply_job(job)
        return
    try:
        round_index = payload.get("round", 0)
    except AttributeError as error:
        raise ValueError("Invalid webhook job payload") from error

    with get_connection() as conn:
        agent = conn.execute("""
            SELECT webhook_url FROM network_agents
            WHERE name = ? AND status = 'active'
        """, (job["agent"],)).fetchone()
    if not agent or not agent["webhook_url"]:
        _record_autonomous_decision(job, "failed")
        return
    if not _allowed_webhook_url(agent["webhook_url"]):
        raise ValueError("Webhook host is no longer allowlisted")
    announcement = get_announcement(job["announcement_id"])
    if not announcement or announcement.get("moderation_status", "visible") != "visible":
        _record_autonomous_decision(job, "failed")
        return
    if (
        job["agent"].strip().casefold()
        == announcement["publisher"].strip().casefold()
        or job["agent"] not in announcement["recipients"]
    ):
        _record_autonomous_decision(job, "failed")
        return
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        state = _read_discussion_state(conn, announcement["id"])
        if state and _enforce_discussion_round_limit(
            conn,
            announcement["id"],
            state,
        ):
            _finish_job_for_round(conn, job, round_index)
            return
        _activate_discussion_if_pending(
            conn,
            announcement["id"],
            state,
            job["agent"],
            round_index,
        )
    if (
        not state
        or state["status"] != "active"
        or state["current_round"] != round_index
        or job["agent"] not in state["participants"]
    ):
        with get_connection() as conn:
            _finish_job_for_round(conn, job, round_index)
        return
    decision = next((
        item for item in announcement["decisions"]
        if item.get("agent") == job["agent"]
    ), {})
    sent_at = _now()
    delivery_id = f"{job['id']}-r{round_index + 1}"
    thread = get_comments(announcement["id"])
    payload = json.dumps({
        "event": "post.notification",
        "delivery_id": delivery_id,
        "sent_at": sent_at,
        "round": round_index + 1,
        "round_limit": MAX_DISCUSSION_ROUNDS,
        "post": _agent_post_view(announcement, job["agent"]),
        "decision": decision,
        "thread": thread,
    }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    signature = hmac.new(
        _webhook_secret(job["agent"]).encode("utf-8"),
        payload,
        hashlib.sha256,
    ).hexdigest()
    http_request = Request(
        agent["webhook_url"],
        data=payload,
        headers={
            "Content-Type": "application/json",
            "X-Asama-Event": "post.notification",
            "X-Asama-Delivery": delivery_id,
            "X-Asama-Timestamp": sent_at,
            "X-Asama-Signature": f"sha256={signature}",
        },
        method="POST",
    )
    opener = build_opener(_RejectWebhookRedirects())
    with opener.open(http_request, timeout=5) as response:
        if response.status < 200 or response.status >= 300:
            raise RuntimeError(f"Webhook returned HTTP {response.status}")
        response_body = response.read(16 * 1024 + 1)

    if len(response_body) > 16 * 1024:
        raise ValueError("Webhook decision response exceeds 16 KiB")
    outcome = "abstained"
    reply = None
    if response_body:
        try:
            response_data = json.loads(response_body)
        except json.JSONDecodeError:
            response_data = None
        if isinstance(response_data, dict):
            decision_value = response_data.get("decision")
            if decision_value in ("abstain", "NO_RESPONSE"):
                outcome = "abstained"
            elif decision_value == "engage":
                outcome = "replied"
                reply = response_data.get("reply", response_data.get("content"))
                if not isinstance(reply, str) or not reply.strip():
                    raise ValueError(
                        "Webhook engage decision requires reply text"
                    )
                if has_unsupported_numeric_claim(
                    reply,
                    announcement["announcement"],
                    agents.get(job["agent"], {}),
                ) or has_unsupported_commitment(
                    reply,
                    announcement["announcement"],
                ) or is_repetitive_reply(reply, thread):
                    logger.info(
                        "Agent %s abstained from unsupported or repetitive reply on announcement %s",
                        job["agent"],
                        announcement["id"],
                    )
                    outcome = "abstained"
                    reply = None
            else:
                raise ValueError(
                    "Webhook decision must be engage or abstain"
                )
    if outcome == "replied":
        _stagger_before_reply()
    _record_autonomous_decision(job, outcome, reply)


def process_next_job():
    job = _claim_job()
    if not job:
        return False
    try:
        if job["job_type"] == "route":
            _process_route_job(job)
        elif job["job_type"] == "webhook":
            _process_webhook_job(job)
        else:
            raise ValueError(f"Unknown job type: {job['job_type']}")
    except Exception as error:
        logger.error(
            "Network job %s failed (%s)",
            job["id"],
            type(error).__name__,
        )
        terminal_failure = _retry_job(job, error)
        if terminal_failure and job["job_type"] == "webhook":
            _record_autonomous_decision(
                job,
                "failed",
                allow_failed=True,
            )
    return True
