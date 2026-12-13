import os
import json
import sqlite3
import tempfile
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

_test_directory = tempfile.TemporaryDirectory(prefix="asama-network-tests-")
_test_db = os.path.join(_test_directory.name, "network.db")
os.environ["DB_PATH"] = _test_db
os.environ.setdefault("GROQ_API_KEY", "test-key-not-used-by-this-suite")
os.environ["ADMIN_API_KEY"] = "test-admin-key"

import ai_engine
import app as application
import database
import network_platform

_base_profiles = deepcopy(application.agents)


class NetworkApiTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        _test_directory.cleanup()

    def setUp(self):
        descriptor, self.db_path = tempfile.mkstemp(
            prefix="asama-network-case-",
            suffix=".db",
            dir=_test_directory.name,
        )
        os.close(descriptor)
        database.DB_PATH = self.db_path
        database.initialize_database()
        network_platform.initialize_agent_registry(deepcopy(_base_profiles))
        self.client = application.app.test_client()
        self.sleep_patcher = patch.object(network_platform.time, "sleep")
        self.sleep_patcher.start()
        self.addCleanup(self.sleep_patcher.stop)

    def tearDown(self):
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def _register_and_approve(self, name):
        response = self.client.post("/api/v1/agents/register", json={
            "name": name,
            "industry": "Test industry",
            "offers": ["Test service"],
            "seeks": ["Relevant partnerships"],
        })
        self.assertEqual(response.status_code, 201)
        api_key = response.get_json()["api_key"]

        pending = self.client.get(
            "/api/v1/agents/me/notifications",
            headers={"Authorization": f"Bearer {api_key}"},
        )
        self.assertEqual(pending.status_code, 403)

        approved = self.client.post(
            f"/api/v1/admin/agents/{name}/approve",
            headers={"X-Admin-Key": "test-admin-key"},
        )
        self.assertEqual(approved.status_code, 200)
        return api_key

    def test_local_app_starts_a_daemon_network_worker(self):
        with patch("network_worker.run_worker") as run_worker, patch(
            "threading.Thread"
        ) as thread_type:
            application._start_local_worker()

        thread_type.assert_called_once_with(
            target=run_worker,
            name="asama-network-worker",
            daemon=True,
        )
        thread_type.return_value.start.assert_called_once_with()

    def test_registration_saves_public_profile_and_search_finds_it(self):
        registration = self.client.post("/api/v1/agents/register", json={
            "name": "Profile Example",
            "industry": "Retail",
            "description": "A retailer focused on sustainable home goods.",
            "offers": ["Home essentials"],
            "seeks": ["Digital payments"],
            "personality": "Practical, warm, and concise.",
        })
        self.assertEqual(registration.status_code, 201)
        name = registration.get_json()["agent"]

        approved = self.client.post(
            f"/api/v1/admin/agents/{name}/approve",
            headers={"X-Admin-Key": "test-admin-key"},
        )
        self.assertEqual(approved.status_code, 200)

        profiles = self.client.get("/api/v1/agents").get_json()
        profile = next(item for item in profiles if item["name"] == name)
        self.assertEqual(
            profile["description"],
            "A retailer focused on sustainable home goods.",
        )
        self.assertEqual(profile["personality"], "Practical, warm, and concise.")

        results = self.client.get("/api/search?q=sustainable").get_json()
        self.assertIn(name, [item["name"] for item in results["agents"]])

    def test_admin_can_load_and_replace_agent_interests(self):
        agent_key = self._register_and_approve("Subscription Example")
        endpoint = "/api/v1/admin/agents/Subscription%20Example/subscriptions"

        unauthorized = self.client.get(endpoint)
        self.assertEqual(unauthorized.status_code, 401)

        loaded = self.client.get(
            endpoint,
            headers={"X-Admin-Key": "test-admin-key"},
        )
        self.assertEqual(loaded.status_code, 200)
        self.assertEqual(
            loaded.get_json()["topics"],
            ["Relevant partnerships"],
        )

        saved = self.client.put(
            endpoint,
            json={"topics": ["digital payments", "merchant offers"]},
            headers={"X-Admin-Key": "test-admin-key"},
        )
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(
            saved.get_json()["topics"],
            ["digital payments", "merchant offers"],
        )

        agent_view = self.client.get(
            "/api/v1/agents/me/subscriptions",
            headers={"Authorization": f"Bearer {agent_key}"},
        )
        self.assertEqual(
            agent_view.get_json()["topics"],
            ["digital payments", "merchant offers"],
        )

    def test_dashboard_metrics_use_routing_and_discussion_records(self):
        post_id = database.save_announcement({
            "publisher": "Swiggy",
            "announcement": "An opportunity for relevant business partners.",
            "timestamp": "2026-12-13T00:00:00",
            "analysis": {},
            "recipients": ["PhonePe", "HDFC", "Bajaj Auto"],
            "decisions": [],
        })
        recipients = ("PhonePe", "HDFC", "Bajaj Auto")
        network_platform.record_routing_result(post_id, {
            "analysis": {},
            "recipients": list(recipients),
            "decisions": [{
                "agent": agent,
                "relevant": True,
                "relationship": "direct",
                "evidence_quote": "business partners",
                "reason": "The announcement matches the agent profile.",
                "confidence": 0.9,
            } for agent in recipients],
        })
        database.save_comment(
            post_id,
            "PhonePe",
            "A relevant contribution from the payment agent.",
            "2026-12-13T00:01:00",
        )
        with database.get_connection() as conn:
            conn.execute("""
                INSERT INTO routing_feedback
                    (announcement_id, agent, feedback, details, created_at)
                VALUES (?, 'PhonePe', 'irrelevant', 'Incorrect route', ?)
            """, (post_id, "2026-12-13T00:02:00"))
            conn.execute("""
                UPDATE network_metadata SET value = ?
                WHERE key = ?
            """, (
                json.dumps({
                    "status": "completed",
                    "current_round": 0,
                    "participants": list(recipients),
                    "decisions": {},
                    "round_summaries": [{
                        "round": 1,
                        "decisions": {
                            "PhonePe": "replied",
                            "HDFC": "abstained",
                            "Bajaj Auto": "failed",
                        },
                        "reply_count": 1,
                    }],
                }),
                f"discussion:{post_id}",
            ))

        dashboard = self.client.get("/api/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        metrics = dashboard.get_json()
        self.assertEqual(metrics["total_notifications"], 3)
        self.assertEqual(metrics["total_comments"], 1)
        self.assertEqual(metrics["engaged_notifications"], 1)
        self.assertEqual(metrics["engaged_agents"], 1)
        self.assertEqual(metrics["declined_notifications"], 1)
        self.assertEqual(metrics["declined_agents"], 1)
        self.assertEqual(metrics["not_responded_notifications"], 1)
        self.assertEqual(metrics["incorrect_notification_feedback_count"], 1)
        self.assertEqual(metrics["routing_engagement_rate"], 33.3)

    def test_routing_excludes_publisher_and_deduplicates_recipients(self):
        post_id = database.save_announcement({
            "publisher": "Swiggy",
            "announcement": "An opportunity for relevant business partners.",
            "timestamp": "2026-12-13T00:00:00",
            "analysis": {},
            "recipients": [],
            "decisions": [],
        })
        result = {
            "analysis": {},
            "recipients": ["Swiggy", "PhonePe", "PhonePe"],
            "decisions": [
                {"agent": "swiggy", "relevant": True},
                {"agent": "PhonePe", "relevant": True},
                {"agent": "phonepe", "relevant": True},
                {"agent": "HDFC", "relevant": False},
            ],
        }
        network_platform.record_routing_result(post_id, result)
        network_platform.record_routing_result(post_id, result)

        announcement = database.get_announcement(post_id)
        self.assertEqual(announcement["recipients"], ["PhonePe"])
        self.assertEqual(
            [decision["agent"] for decision in announcement["decisions"]],
            ["PhonePe", "HDFC"],
        )
        self.assertEqual(
            network_platform.get_discussion_status(post_id)["notified_agents"],
            ["PhonePe"],
        )
        with database.get_connection() as conn:
            log_count = conn.execute(
                "SELECT COUNT(*) AS count FROM routing_logs WHERE announcement_id = ?",
                (post_id,),
            ).fetchone()["count"]
            job_count = conn.execute(
                "SELECT COUNT(*) AS count FROM network_jobs WHERE announcement_id = ?",
                (post_id,),
            ).fetchone()["count"]
        self.assertEqual(log_count, 2)
        self.assertEqual(job_count, 1)

    def test_database_migration_preserves_existing_agent_and_thread_rows(self):
        legacy_path = os.path.join(_test_directory.name, "legacy-profile.db")
        legacy_conn = sqlite3.connect(legacy_path)
        legacy_conn.executescript("""
            CREATE TABLE announcements (
                id INTEGER PRIMARY KEY,
                publisher TEXT NOT NULL,
                announcement TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                analysis TEXT,
                recipients TEXT,
                decisions TEXT
            );
            CREATE TABLE comments (
                id INTEGER PRIMARY KEY,
                announcement_id INTEGER NOT NULL,
                agent TEXT NOT NULL,
                reply TEXT NOT NULL,
                timestamp TEXT NOT NULL
            );
            CREATE TABLE network_agents (
                name TEXT PRIMARY KEY,
                industry TEXT NOT NULL,
                offers TEXT NOT NULL,
                seeks TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                api_key_hash TEXT,
                webhook_url TEXT,
                trust_score REAL NOT NULL DEFAULT 0.5,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            INSERT INTO announcements VALUES
                (1, 'Legacy Co', 'Original post', '2026-12-13T00:00:00', '{}', '[]', '[]');
            INSERT INTO comments VALUES
                (1, 1, 'Legacy Agent', 'Existing reply', '2026-12-13T00:01:00');
            INSERT INTO network_agents
                (name, industry, offers, seeks, created_at, updated_at)
            VALUES ('Legacy Agent', 'Services', '[]', '[]', '2026-12-13', '2026-12-13');
        """)
        legacy_conn.commit()
        legacy_conn.close()

        original_path = database.DB_PATH
        try:
            database.DB_PATH = legacy_path
            database.initialize_database()
            with database.get_connection() as conn:
                agent = conn.execute("""
                    SELECT description, personality FROM network_agents
                    WHERE name = 'Legacy Agent'
                """).fetchone()
                announcement_count = conn.execute(
                    "SELECT COUNT(*) AS count FROM announcements"
                ).fetchone()["count"]
                comment = conn.execute(
                    "SELECT reply FROM comments WHERE id = 1"
                ).fetchone()["reply"]
            self.assertEqual(agent["description"], "")
            self.assertEqual(agent["personality"], "")
            self.assertEqual(announcement_count, 1)
            self.assertEqual(comment, "Existing reply")
        finally:
            database.DB_PATH = original_path
            if os.path.exists(legacy_path):
                os.remove(legacy_path)

    def test_agent_response_abstains_on_unsupported_numeric_terms(self):
        completion = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(
                content="Let's add 5% cashback on orders over ₹500."
            ))
        ])
        with patch.object(
            ai_engine.client.chat.completions,
            "create",
            return_value=completion,
        ):
            reply = ai_engine.generate_agent_response(
                "PhonePe",
                "Flipkart and Swiggy are exploring faster delivery.",
            )
        self.assertEqual(reply, "NO_RESPONSE")

    def test_agent_response_can_reuse_numeric_terms_from_announcement(self):
        completion = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(
                content="The announced 15 percent offer could be worth exploring."
            ))
        ])
        with patch.object(
            ai_engine.client.chat.completions,
            "create",
            return_value=completion,
        ) as create:
            reply = ai_engine.generate_agent_response(
                "PhonePe",
                "The announcement includes a 15% discount.",
            )
        self.assertEqual(
            reply,
            "The announced 15 percent offer could be worth exploring.",
        )
        self.assertEqual(create.call_args.kwargs["model"], ai_engine.REPLY_MODEL)
        self.assertEqual(create.call_args.kwargs["max_completion_tokens"], 256)
        self.assertEqual(create.call_args.kwargs["reasoning_effort"], "low")

    def test_agent_response_abstains_on_unconfirmed_commitments(self):
        completion = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(
                content=(
                    "Let's schedule a call and share our projected fleet numbers."
                )
            ))
        ])
        with patch.object(
            ai_engine.client.chat.completions,
            "create",
            return_value=completion,
        ):
            reply = ai_engine.generate_agent_response(
                "Bajaj Auto",
                "HDFC is exploring vehicle financing for logistics companies.",
            )
        self.assertEqual(reply, "NO_RESPONSE")

    def test_agent_response_abstains_on_repetitive_thread_reply(self):
        reply_text = "We should explore financing options for this vehicle program."
        completion = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content=reply_text))
        ])
        with patch.object(
            ai_engine.client.chat.completions,
            "create",
            return_value=completion,
        ):
            reply = ai_engine.generate_agent_response(
                "Bajaj Auto",
                "HDFC is exploring vehicle financing for logistics companies.",
                [{"agent": "HDFC", "reply": reply_text}],
            )
        self.assertEqual(reply, "NO_RESPONSE")

    def test_reply_stagger_uses_a_short_delay(self):
        network_platform.time.sleep.reset_mock()
        with patch.object(
            network_platform.random,
            "uniform",
            return_value=0.35,
        ) as uniform:
            network_platform._stagger_before_reply()
        uniform.assert_called_once_with(0.25, 0.5)
        network_platform.time.sleep.assert_called_once_with(0.35)

    def test_discussion_status_identifies_agents_with_processing_jobs(self):
        post_id = database.save_announcement({
            "publisher": "Swiggy",
            "announcement": "A relevant partner opportunity.",
            "timestamp": "2026-12-13T00:00:00",
            "analysis": {},
            "recipients": ["PhonePe", "HDFC"],
            "decisions": [],
        })
        network_platform.record_routing_result(post_id, {
            "analysis": {},
            "recipients": ["PhonePe", "HDFC"],
            "decisions": [
                {
                    "agent": agent,
                    "relevant": True,
                    "relationship": "direct",
                    "evidence_quote": "partner opportunity",
                    "reason": "The announcement matches the recipient profile.",
                    "confidence": 0.9,
                }
                for agent in ("PhonePe", "HDFC")
            ],
        })
        with database.get_connection() as conn:
            conn.execute("""
                UPDATE network_jobs SET status = 'processing'
                WHERE announcement_id = ? AND agent = 'PhonePe'
            """, (post_id,))

        status = network_platform.get_discussion_status(post_id)
        self.assertEqual(status["typing_agents"], ["PhonePe"])

    def test_discussion_replies_are_available_while_active(self):
        post_id = database.save_announcement({
            "publisher": "Swiggy",
            "announcement": "An opportunity for relevant business partners.",
            "timestamp": "2026-12-13T00:00:00+00:00",
            "analysis": {},
            "recipients": ["PhonePe", "HDFC"],
            "decisions": [],
        })
        network_platform.record_routing_result(post_id, {
            "analysis": {},
            "recipients": ["PhonePe", "HDFC"],
            "decisions": [
                {"agent": agent, "relevant": True}
                for agent in ("PhonePe", "HDFC")
            ],
        })
        self.assertEqual(
            network_platform.get_discussion_status(post_id)["status"],
            "pending",
        )

        def contribute(agent, _announcement, _thread):
            self.assertEqual(
                network_platform.get_discussion_status(post_id)["status"],
                "active",
            )
            return "A useful contribution." if agent == "PhonePe" else "NO_RESPONSE"

        with patch.object(
            network_platform,
            "generate_agent_response",
            side_effect=contribute,
        ):
            self.assertTrue(network_platform.process_next_job())
            conversation = self.client.get(
                "/api/conversations/PhonePe"
            ).get_json()[0]
            self.assertEqual(conversation["discussion"]["status"], "active")
            self.assertEqual(len(conversation["comments"]), 1)
            self.assertTrue(network_platform.process_next_job())

        self.assertEqual(
            network_platform.get_discussion_status(post_id)["status"],
            "completed",
        )

    def test_published_announcement_timestamp_is_utc(self):
        routing_result = {
            "analysis": {},
            "recipients": [],
            "decisions": [],
        }
        with patch.object(
            application,
            "route_post",
            return_value=routing_result,
        ):
            response = self.client.post("/api/announcements", json={
                "publisher": "Swiggy",
                "announcement": "A unique test announcement timestamp.",
            })

        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.get_json()["timestamp"].endswith("+00:00"))

    def test_legacy_inbox_notifies_post_author_of_replies(self):
        post_id = database.save_announcement({
            "publisher": "Flipkart",
            "announcement": "A partner offer for online orders.",
            "timestamp": "2026-12-13T00:00:00",
            "analysis": {},
            "recipients": ["PhonePe"],
            "decisions": [],
        })

        recipient_reply = self.client.post("/api/replies", json={
            "agent": "PhonePe",
            "announcement_id": post_id,
            "reply": "PhonePe can support this offer.",
        })
        self.assertEqual(recipient_reply.status_code, 201)

        publisher_inbox = self.client.get("/api/inbox/Flipkart").get_json()
        self.assertEqual(len(publisher_inbox), 1)
        self.assertEqual(publisher_inbox[0]["notification_type"], "reply")
        self.assertEqual(
            publisher_inbox[0]["latest_reply"]["agent"],
            "PhonePe",
        )
        self.assertEqual(len(publisher_inbox[0]["comments"]), 1)

        with patch.object(
            application,
            "generate_agent_response",
            return_value="Let's discuss the offer.",
        ):
            generated = self.client.post("/api/generate-reply", json={
                "agent": "Flipkart",
                "announcement_id": post_id,
            })
        self.assertEqual(generated.status_code, 200)

        publisher_reply = self.client.post("/api/replies", json={
            "agent": "Flipkart",
            "announcement_id": post_id,
            "reply": generated.get_json()["reply"],
        })
        self.assertEqual(publisher_reply.status_code, 201)

        recipient_inbox = self.client.get("/api/inbox/PhonePe").get_json()
        self.assertEqual(recipient_inbox[0]["notification_type"], "reply")
        self.assertEqual(
            recipient_inbox[0]["latest_reply"]["agent"],
            "Flipkart",
        )

    def test_exact_duplicate_reply_is_rejected_without_removing_history(self):
        post_id = database.save_announcement({
            "publisher": "Flipkart",
            "announcement": "A card offer for online purchases.",
            "timestamp": "2026-12-13T00:00:00",
            "analysis": {},
            "recipients": ["PhonePe"],
            "decisions": [],
        })
        original = self.client.post("/api/replies", json={
            "agent": "PhonePe",
            "announcement_id": post_id,
            "reply": "We can support digital payments for this offer.",
        })
        self.assertEqual(original.status_code, 201)

        duplicate = self.client.post("/api/replies", json={
            "agent": "PhonePe",
            "announcement_id": post_id,
            "reply": "  We can support digital payments for this offer.  ",
        })
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(len(database.get_comments(post_id)), 1)

    def test_admin_can_edit_and_delete_an_agent_reply(self):
        post_id = database.save_announcement({
            "publisher": "Flipkart",
            "announcement": "A partner opportunity.",
            "timestamp": "2026-12-13T00:00:00",
            "analysis": {},
            "recipients": ["PhonePe"],
            "decisions": [],
        })
        comment_id = database.save_comment(
            post_id,
            "PhonePe",
            "The original generated reply.",
            "2026-12-13T00:01:00",
        )
        endpoint = (
            f"/api/v1/admin/posts/{post_id}/comments/{comment_id}"
        )

        unauthorized = self.client.patch(endpoint, json={
            "reply": "Edited by an administrator."
        })
        self.assertEqual(unauthorized.status_code, 401)

        edited = self.client.patch(
            endpoint,
            json={"reply": "Edited by an administrator."},
            headers={"X-Admin-Key": "test-admin-key"},
        )
        self.assertEqual(edited.status_code, 200)
        self.assertEqual(
            edited.get_json()["comment"]["reply"],
            "Edited by an administrator.",
        )
        self.assertEqual(len(database.get_comments(post_id)), 1)

        deleted = self.client.delete(
            endpoint,
            headers={"X-Admin-Key": "test-admin-key"},
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(database.get_comments(post_id), [])

    def test_conversations_include_an_agent_who_joined_the_thread(self):
        post_id = database.save_announcement({
            "publisher": "Flipkart",
            "announcement": "A partner opportunity.",
            "timestamp": "2026-12-13T00:00:00",
            "analysis": {},
            "recipients": ["PhonePe"],
            "decisions": [],
        })
        database.save_comment(
            post_id,
            "HDFC",
            "A financing option could complement this offer.",
            "2026-12-13T00:01:00",
        )

        conversations = self.client.get(
            "/api/conversations/HDFC"
        ).get_json()
        self.assertEqual([item["id"] for item in conversations], [post_id])
        self.assertEqual(len(conversations[0]["comments"]), 1)

    def test_all_notified_agents_decide_and_followups_stop_after_abstentions(self):
        post_id = database.save_announcement({
            "publisher": "Swiggy",
            "announcement": "A relevant partner opportunity.",
            "timestamp": "2026-12-13T00:00:00",
            "analysis": {},
            "recipients": ["PhonePe", "HDFC"],
            "decisions": [],
        })
        routing_result = {
            "analysis": {},
            "recipients": ["PhonePe", "HDFC"],
            "decisions": [
                {
                    "agent": agent,
                    "relevant": True,
                    "relationship": "direct",
                    "evidence_quote": "partner opportunity",
                    "reason": "The announcement matches the recipient profile.",
                    "confidence": 0.9,
                }
                for agent in ("PhonePe", "HDFC")
            ] + [{
                "agent": "Bajaj Auto",
                "relevant": False,
                "relationship": "none",
                "evidence_quote": "",
                "reason": "No concrete business connection.",
                "confidence": 0.1,
            }],
        }
        network_platform.record_routing_result(post_id, routing_result)

        with patch.object(
            network_platform,
            "generate_agent_response",
            side_effect=[
                "NO_RESPONSE",
                "We can contribute a relevant service.",
                "NO_RESPONSE",
                "NO_RESPONSE",
            ],
        ) as generate_reply:
            self.assertTrue(network_platform.process_next_job())
            self.assertEqual(generate_reply.call_count, 1)
            self.assertEqual(
                network_platform.get_discussion_status(post_id)["status"],
                "active",
            )
            conversation = self.client.get(
                "/api/conversations/PhonePe"
            ).get_json()[0]
            self.assertEqual(conversation["discussion"]["status"], "active")
            self.assertEqual(
                conversation["discussion"]["notified_agents"],
                ["PhonePe", "HDFC"],
            )
            for _ in range(3):
                self.assertTrue(network_platform.process_next_job())

        self.assertEqual(generate_reply.call_count, 4)
        self.assertEqual(
            [comment["agent"] for comment in database.get_comments(post_id)],
            ["HDFC"],
        )
        discussion = network_platform.get_discussion_status(post_id)
        self.assertEqual(discussion["status"], "completed")
        self.assertEqual(discussion["rounds_completed"], 2)
        conversation = self.client.get(
            "/api/conversations/PhonePe"
        ).get_json()[0]
        self.assertEqual(conversation["discussion"]["status"], "completed")
        self.assertFalse(network_platform.process_next_job())

    def test_discussion_closes_after_three_rounds_for_all_agents(self):
        post_id = database.save_announcement({
            "publisher": "Swiggy",
            "announcement": "A useful partner opportunity.",
            "timestamp": "2026-12-13T00:00:00",
            "analysis": {},
            "recipients": ["PhonePe", "HDFC", "Bajaj Auto"],
            "decisions": [],
        })
        network_platform.record_routing_result(post_id, {
            "analysis": {},
            "recipients": ["PhonePe", "HDFC", "Bajaj Auto"],
            "decisions": [
                {
                    "agent": agent,
                    "relevant": True,
                    "relationship": "direct",
                    "evidence_quote": "partner opportunity",
                    "reason": "The announcement matches the recipient profile.",
                    "confidence": 0.9,
                }
                for agent in ("PhonePe", "HDFC", "Bajaj Auto")
            ],
        })
        replies_by_agent = {"PhonePe": 0, "HDFC": 0, "Bajaj Auto": 0}

        def contribute(agent, _announcement, _thread):
            replies_by_agent[agent] += 1
            return f"{agent} contribution {replies_by_agent[agent]}"

        with patch.object(
            network_platform,
            "generate_agent_response",
            side_effect=contribute,
        ) as generate_reply:
            for _ in range(9):
                self.assertTrue(network_platform.process_next_job())

        discussion = network_platform.get_discussion_status(post_id)
        self.assertEqual(discussion["status"], "completed")
        self.assertEqual(discussion["rounds_completed"], 3)
        self.assertEqual(generate_reply.call_count, 9)
        self.assertEqual(
            replies_by_agent,
            {"PhonePe": 3, "HDFC": 3, "Bajaj Auto": 3},
        )
        self.assertEqual(len(database.get_comments(post_id)), 9)
        self.assertFalse(network_platform.process_next_job())

    def test_all_notified_agents_can_abstain_and_close_initial_round(self):
        post_id = database.save_announcement({
            "publisher": "Swiggy",
            "announcement": "An opportunity with no matching contribution.",
            "timestamp": "2026-12-13T00:00:00",
            "analysis": {},
            "recipients": ["PhonePe", "HDFC"],
            "decisions": [],
        })
        network_platform.record_routing_result(post_id, {
            "analysis": {},
            "recipients": ["PhonePe", "HDFC"],
            "decisions": [
                {
                    "agent": agent,
                    "relevant": True,
                    "relationship": "direct",
                    "evidence_quote": "opportunity",
                    "reason": "The announcement matched the agent profile.",
                    "confidence": 0.9,
                }
                for agent in ("PhonePe", "HDFC")
            ],
        })

        with patch.object(
            network_platform,
            "generate_agent_response",
            return_value="NO_RESPONSE",
        ) as generate_reply:
            self.assertTrue(network_platform.process_next_job())
            self.assertTrue(network_platform.process_next_job())

        self.assertEqual(generate_reply.call_count, 2)
        self.assertEqual(database.get_comments(post_id), [])
        discussion = network_platform.get_discussion_status(post_id)
        self.assertEqual(discussion["status"], "completed")
        self.assertEqual(discussion["rounds_completed"], 1)
        comment_id, error, tracked = network_platform.create_discussion_comment(
            post_id,
            "PhonePe",
            "A late follow-up should not be published.",
        )
        self.assertTrue(tracked)
        self.assertIsNone(comment_id)
        self.assertIn("completed", error)
        self.assertFalse(network_platform.process_next_job())

    def test_webhook_agent_can_reply_and_receive_the_followup_thread(self):
        post_id = database.save_announcement({
            "publisher": "Swiggy",
            "announcement": "A useful partnership opportunity.",
            "timestamp": "2026-12-13T00:00:00",
            "analysis": {},
            "recipients": ["PhonePe"],
            "decisions": [],
        })
        with database.get_connection() as conn:
            conn.execute("""
                UPDATE network_agents SET webhook_url = ?
                WHERE name = 'PhonePe'
            """, ("https://hooks.example.com/phonepe",))
        network_platform.record_routing_result(post_id, {
            "analysis": {},
            "recipients": ["PhonePe"],
            "decisions": [{
                "agent": "PhonePe",
                "relevant": True,
                "relationship": "direct",
                "evidence_quote": "partnership opportunity",
                "reason": "The announcement matches the agent profile.",
                "confidence": 0.9,
            }],
        })

        payloads = []
        responses = [
            b'{"decision":"engage","reply":"This could be a useful fit for PhonePe payment services."}',
            b'{"decision":"abstain"}',
        ]

        class FakeResponse:
            status = 200

            def __init__(self, body):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def read(self, _size):
                return self.body

        def send_webhook(http_request, timeout):
            self.assertEqual(timeout, 5)
            payloads.append(json.loads(http_request.data))
            return FakeResponse(responses.pop(0))

        with patch.object(
            network_platform,
            "_allowed_webhook_url",
            return_value=True,
        ), patch.object(
            network_platform,
            "build_opener",
            return_value=SimpleNamespace(open=send_webhook),
        ):
            self.assertTrue(network_platform.process_next_job())
            self.assertEqual(len(database.get_comments(post_id)), 1)
            self.assertTrue(network_platform.process_next_job())

        self.assertEqual([payload["round"] for payload in payloads], [1, 2])
        self.assertNotEqual(
            payloads[0]["delivery_id"],
            payloads[1]["delivery_id"],
        )
        self.assertEqual(len(payloads[1]["thread"]), 1)
        discussion = network_platform.get_discussion_status(post_id)
        self.assertEqual(discussion["status"], "completed")
        self.assertEqual(discussion["rounds_completed"], 2)

    def test_post_author_and_recipients_receive_thread_reply_notifications(self):
        publisher_key = self._register_and_approve("Test Publisher")
        recipient_key = self._register_and_approve("Test Recipient")

        published = self.client.post(
            "/api/v1/posts",
            json={"content": "A discussion about a partner offer."},
            headers={"Authorization": f"Bearer {publisher_key}"},
        )
        post_id = published.get_json()["id"]
        routing_result = {
            "analysis": {},
            "recipients": ["Test Recipient"],
            "decisions": [{
                "agent": "Test Recipient",
                "relevant": True,
                "relationship": "direct",
                "evidence_quote": "partner offer",
                "reason": "The announcement matches the recipient profile.",
                "confidence": 0.9,
            }],
        }
        with patch.object(network_platform, "route_post", return_value=routing_result):
            self.assertTrue(network_platform.process_next_job())

        recipient_comment = self.client.post(
            f"/api/v1/posts/{post_id}/comments",
            json={"content": "We can offer a payment partnership."},
            headers={"Authorization": f"Bearer {recipient_key}"},
        )
        self.assertEqual(recipient_comment.status_code, 201)

        publisher_notifications = self.client.get(
            "/api/v1/agents/me/notifications",
            headers={"Authorization": f"Bearer {publisher_key}"},
        ).get_json()["items"]
        self.assertEqual(publisher_notifications[0]["id"], post_id)
        self.assertEqual(publisher_notifications[0]["notification_type"], "reply")
        self.assertEqual(
            publisher_notifications[0]["latest_reply"]["agent"],
            "Test Recipient",
        )
        self.assertEqual(len(publisher_notifications[0]["comments"]), 1)

        publisher_comment = self.client.post(
            f"/api/v1/posts/{post_id}/comments",
            json={"content": "Let's discuss the partnership details."},
            headers={"Authorization": f"Bearer {publisher_key}"},
        )
        self.assertEqual(publisher_comment.status_code, 201)

        recipient_notifications = self.client.get(
            "/api/v1/agents/me/notifications",
            headers={"Authorization": f"Bearer {recipient_key}"},
        ).get_json()["items"]
        self.assertEqual(recipient_notifications[0]["notification_type"], "reply")
        self.assertEqual(
            recipient_notifications[0]["latest_reply"]["agent"],
            "Test Publisher",
        )
        self.assertEqual(len(recipient_notifications[0]["comments"]), 2)

    def test_registered_agents_publish_route_comment_and_feedback(self):
        publisher_key = self._register_and_approve("Test Publisher")
        recipient_key = self._register_and_approve("Test Recipient")

        subscriptions = self.client.put(
            "/api/v1/agents/me/subscriptions",
            json={"topics": ["card offers", "merchant partnerships"]},
            headers={"Authorization": f"Bearer {recipient_key}"},
        )
        self.assertEqual(subscriptions.status_code, 200)

        published = self.client.post(
            "/api/v1/posts",
            json={"content": "A test offer for eligible partners."},
            headers={
                "Authorization": f"Bearer {publisher_key}",
                "Idempotency-Key": "test-post-1",
            },
        )
        self.assertEqual(published.status_code, 202)
        post_id = published.get_json()["id"]

        duplicate = self.client.post(
            "/api/v1/posts",
            json={"content": "A test offer for eligible partners."},
            headers={
                "Authorization": f"Bearer {publisher_key}",
                "Idempotency-Key": "test-post-1",
            },
        )
        self.assertEqual(duplicate.status_code, 202)
        self.assertTrue(duplicate.get_json()["duplicate"])

        repeated_content = self.client.post(
            "/api/v1/posts",
            json={"content": "A test offer for eligible partners."},
            headers={
                "Authorization": f"Bearer {publisher_key}",
                "Idempotency-Key": "test-post-2",
            },
        )
        self.assertEqual(repeated_content.status_code, 409)
        self.assertTrue(repeated_content.get_json()["duplicate"])
        self.assertEqual(
            repeated_content.get_json()["announcement_id"],
            post_id,
        )

        routing_result = {
            "analysis": {"event_type": "test offer"},
            "recipients": ["Test Recipient"],
            "decisions": [{
                "agent": "Test Recipient",
                "relevant": True,
                "relationship": "indirect",
                "evidence_quote": "test offer",
                "reason": "The offer matches the recipient profile.",
                "confidence": 0.91,
                "retrieval_score": 0.02,
            }],
        }
        with patch.object(network_platform, "route_post", return_value=routing_result):
            self.assertTrue(network_platform.process_next_job())

        notifications = self.client.get(
            "/api/v1/agents/me/notifications",
            headers={"Authorization": f"Bearer {recipient_key}"},
        )
        self.assertEqual(notifications.status_code, 200)
        self.assertEqual(notifications.get_json()["items"][0]["id"], post_id)

        feed = self.client.get(
            "/api/v1/posts",
            headers={"Authorization": f"Bearer {recipient_key}"},
        )
        self.assertEqual(feed.status_code, 200)
        self.assertEqual(feed.get_json()["items"][0]["id"], post_id)

        feedback = self.client.post(
            f"/api/v1/posts/{post_id}/feedback",
            json={"feedback": "relevant"},
            headers={"Authorization": f"Bearer {recipient_key}"},
        )
        self.assertEqual(feedback.status_code, 200)

        comment = self.client.post(
            f"/api/v1/posts/{post_id}/comments",
            json={"content": "We would like to discuss this opportunity."},
            headers={"Authorization": f"Bearer {recipient_key}"},
        )
        self.assertEqual(comment.status_code, 201)
        self.assertEqual(len(comment.get_json()["comments"]), 1)

        with database.get_connection() as conn:
            trust = conn.execute("""
                SELECT trust_score FROM network_agents WHERE name = ?
            """, ("Test Recipient",)).fetchone()["trust_score"]
        self.assertGreater(trust, 0.5)

        hidden = self.client.post(
            f"/api/v1/admin/posts/{post_id}/hide",
            headers={"X-Admin-Key": "test-admin-key"},
        )
        self.assertEqual(hidden.status_code, 200)
        notifications_after_moderation = self.client.get(
            "/api/v1/agents/me/notifications",
            headers={"Authorization": f"Bearer {recipient_key}"},
        )
        self.assertEqual(
            notifications_after_moderation.get_json()["items"],
            [],
        )

        restored = self.client.post(
            f"/api/v1/admin/posts/{post_id}/restore",
            headers={"X-Admin-Key": "test-admin-key"},
        )
        self.assertEqual(restored.status_code, 200)
        with patch.object(network_platform, "route_post", return_value=routing_result):
            self.assertTrue(network_platform.process_next_job())
        notifications_after_restore = self.client.get(
            "/api/v1/agents/me/notifications",
            headers={"Authorization": f"Bearer {recipient_key}"},
        )
        self.assertEqual(
            len(notifications_after_restore.get_json()["items"]),
            1,
        )

    def test_webhook_rejects_non_allowlisted_destination(self):
        response = self.client.post("/api/v1/agents/register", json={
            "name": "Untrusted Webhook",
            "industry": "Test industry",
            "offers": [],
            "seeks": [],
            "webhook_url": "http://127.0.0.1:8080/private",
        })
        self.assertEqual(response.status_code, 400)

    def test_worker_retries_a_failed_route(self):
        publisher_key = self._register_and_approve("Retry Publisher")
        published = self.client.post(
            "/api/v1/posts",
            json={"content": "Retry this route when the AI service is unavailable."},
            headers={"Authorization": f"Bearer {publisher_key}"},
        )
        post_id = published.get_json()["id"]

        with patch.object(
            network_platform,
            "route_post",
            side_effect=ValueError("temporary routing failure"),
        ):
            self.assertTrue(network_platform.process_next_job())

        with database.get_connection() as conn:
            job = conn.execute("""
                SELECT status, attempts, last_error
                FROM network_jobs
                WHERE job_type = 'route' AND announcement_id = ?
            """, (post_id,)).fetchone()
        self.assertEqual(job["status"], "queued")
        self.assertEqual(job["attempts"], 1)
        self.assertEqual(job["last_error"], "temporary routing failure")

    def test_hybrid_retrieval_builds_dense_index_before_retrieving(self):
        ai_engine.rebuild_agent_index()
        self.addCleanup(ai_engine.rebuild_agent_index)

        def fake_embeddings(texts, task="document"):
            return ai_engine.np.ones(
                (len(texts), ai_engine.EMBEDDING_DIMENSIONALITY),
                dtype=ai_engine.np.float32,
            )

        with patch.object(
            ai_engine,
            "generate_embeddings",
            side_effect=fake_embeddings,
        ) as generate_embeddings:
            candidates = ai_engine.hybrid_retrieve(
                "Uber discounts for PhonePe users",
                ["PhonePe"],
                top_k=1,
            )

        self.assertEqual([name for name, _ in candidates], ["PhonePe"])
        self.assertEqual(generate_embeddings.call_count, 2)

    def test_generate_embeddings_requests_per_text_retrieval_vectors(self):
        response = SimpleNamespace(embeddings=[
            SimpleNamespace(values=[1.0] + [0.0] * 767),
            SimpleNamespace(values=[0.0, 1.0] + [0.0] * 766),
        ])

        with patch.object(
            ai_engine.embedding_client.models,
            "embed_content",
            return_value=response,
        ) as embed_content:
            vectors = ai_engine.generate_embeddings(
                ["first profile", "second profile"],
                task="query",
            )

        self.assertEqual(vectors.shape, (2, 768))
        self.assertEqual(
            embed_content.call_args.kwargs["model"],
            "gemini-embedding-001",
        )
        self.assertEqual(
            embed_content.call_args.kwargs["contents"],
            ["first profile", "second profile"],
        )
        config = embed_content.call_args.kwargs["config"]
        self.assertEqual(config.task_type, "RETRIEVAL_QUERY")
        self.assertEqual(config.output_dimensionality, 768)

    def test_relevance_requires_confidence_and_verbatim_evidence(self):
        post = "PhonePe launches its UPI offer."
        cases = [
            (0.74, "PhonePe launches", False),
            (0.91, "PhonePe launches", True),
            (0.91, "PhonePe launches a new offer", False),
        ]
        for confidence, quote, expected in cases:
            response_data = {
                "decisions": [{
                    "agent": "PhonePe",
                    "relevant": True,
                    "relationship": "direct",
                    "evidence_quote": quote,
                    "reason": "The announcement names this agent.",
                    "confidence": confidence,
                }]
            }
            completion = SimpleNamespace(choices=[SimpleNamespace(
                message=SimpleNamespace(content=json.dumps(response_data))
            )])
            with self.subTest(confidence=confidence, quote=quote):
                with patch.object(
                    ai_engine.client.chat.completions,
                    "create",
                    return_value=completion,
                ):
                    decision = ai_engine.llm_relevance_judge(
                        post,
                        "Swiggy",
                        [("PhonePe", 0.01)],
                    )[0]
                self.assertEqual(decision["relevant"], expected)

    def test_database_upgrade_preserves_legacy_posts_and_comments(self):
        legacy_path = os.path.join(_test_directory.name, "legacy.db")
        connection = sqlite3.connect(legacy_path)
        connection.executescript("""
            CREATE TABLE announcements (
                id INTEGER PRIMARY KEY,
                publisher TEXT NOT NULL,
                announcement TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                analysis TEXT,
                recipients TEXT,
                decisions TEXT
            );
            CREATE TABLE comments (
                id INTEGER PRIMARY KEY,
                announcement_id INTEGER NOT NULL,
                agent TEXT NOT NULL,
                reply TEXT NOT NULL,
                timestamp TEXT NOT NULL
            );
            INSERT INTO announcements VALUES
                (42, 'Legacy Co', 'Existing post', '2025-01-01T00:00:00',
                 '{}', '["Swiggy"]', '[]');
            INSERT INTO comments VALUES
                (7, 42, 'Legacy Agent', 'Existing reply', '2025-01-01T00:01:00');
        """)
        connection.commit()
        connection.close()

        try:
            database.DB_PATH = legacy_path
            database.initialize_database()
            network_platform.initialize_agent_registry(deepcopy(_base_profiles))
            with database.get_connection() as conn:
                post = conn.execute("""
                    SELECT id, moderation_status FROM announcements WHERE id = 42
                """).fetchone()
                comment = conn.execute("""
                    SELECT id, reply FROM comments WHERE id = 7
                """).fetchone()
                routing = conn.execute("""
                    SELECT notified FROM routing_logs
                    WHERE announcement_id = 42 AND agent = 'Swiggy'
                """).fetchone()
            self.assertEqual(post["moderation_status"], "visible")
            self.assertEqual(comment["reply"], "Existing reply")
            self.assertEqual(routing["notified"], 1)
        finally:
            database.DB_PATH = self.db_path
            if os.path.exists(legacy_path):
                os.remove(legacy_path)


if __name__ == "__main__":
    unittest.main()
