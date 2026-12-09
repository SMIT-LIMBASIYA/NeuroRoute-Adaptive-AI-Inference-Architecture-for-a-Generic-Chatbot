"""HTTP API and web UI (skipped when FastAPI or httpx is not installed: pip install ".[api,dev]")."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from unittest import mock

try:
    from fastapi.testclient import TestClient
except (ImportError, RuntimeError):  # pragma: no cover - newer Starlette raises RuntimeError when httpx is missing
    TestClient = None

NO_CLIENT = 'needs fastapi and httpx: pip install -e ".[api,dev]"'


@unittest.skipIf(TestClient is None, NO_CLIENT)
class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        # Offline pipeline, no admin token (admin routes open in offline mode), results in a temp folder.
        cls.env = mock.patch.dict(os.environ, {"NEUROROUTE_MODE": "offline", "NEUROROUTE_EVAL_DIR": cls.tmp.name})
        cls.env.start()
        for var in ("NEUROROUTE_ADMIN_TOKEN", "NEUROROUTE_DEFAULT_USER_ID"):
            os.environ.pop(var, None)
        from neuroroute.api import app

        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.tmp.cleanup()

    def chat(self, query, session_id=None, user="u1"):
        r = self.client.post("/chat", json={"query": query, "session_id": session_id}, headers={"X-User-Id": user})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_ui_and_info(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("NeuroRoute", page.text)
        self.assertEqual(self.client.get("/static/js/main.js").status_code, 200)
        self.assertEqual(self.client.get("/health").json()["status"], "ok")
        config = self.client.get("/config").json()
        self.assertIn("M1", config["tiers"])
        self.assertIn("reranker", config["retrieval"])

    def test_chat_returns_trace_checks_and_memory(self):
        first = self.chat("How much do workshops cost for non-members?", "api-s1")
        self.assertEqual(first["route"], "rag")
        self.assertTrue(first["trace"])
        self.assertIn("confidence", first["validation"])
        follow = self.chat("and for members?", "api-s1")
        self.assertTrue(follow["is_followup"])
        turns = self.client.get("/chat/sessions/api-s1", headers={"X-User-Id": "u1"}).json()["turns"]
        self.assertEqual(len(turns), 2)
        # Another user cannot read this session.
        other = self.client.get("/chat/sessions/api-s1", headers={"X-User-Id": "u2"}).json()["turns"]
        self.assertEqual(other, [])
        self.assertTrue(self.client.delete("/chat/sessions/api-s1", headers={"X-User-Id": "u1"}).json()["cleared"])

    def test_chat_stream_sends_each_step_then_the_answer(self):
        r = self.client.post("/chat/stream", json={"query": "When do orientation sessions run for new members?",
                                                   "session_id": "api-stream"}, headers={"X-User-Id": "u1"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.headers["content-type"].startswith("application/x-ndjson"))
        events = [json.loads(line) for line in r.text.splitlines() if line.strip()]
        types = [e["type"] for e in events]
        self.assertEqual(types[-1], "result")
        self.assertIn("step_start", types)
        self.assertIn("step_end", types)
        result = events[-1]["data"]
        self.assertEqual(result["route"], "rag")
        streamed = {(e["step"], e["start_ms"]) for e in events if e["type"] == "step_end"}
        self.assertEqual(streamed, {(s["step"], s["start_ms"]) for s in result["trace"]})

    def test_chat_stream_reports_errors_in_the_stream(self):
        from neuroroute.api.routes import chat as chat_routes

        with mock.patch.object(chat_routes.pipeline, "handle", side_effect=RuntimeError("provider down")):
            r = self.client.post("/chat/stream", json={"query": "hello there"}, headers={"X-User-Id": "u1"})
        last = json.loads(r.text.splitlines()[-1])
        self.assertEqual(last["type"], "error")
        self.assertIn("provider down", last["detail"])

    def test_anonymous_user_cannot_read_records(self):
        r = self.chat("Which events am I registered for?", user="anonymous")
        self.assertTrue(r["blocked"])
        self.assertNotIn("Annual Summit", r["answer"])

    def test_feedback_and_dashboard(self):
        r = self.chat("When do orientation sessions run for new members?")
        self.assertTrue(self.client.post("/feedback", json={"request_id": r["request_id"], "rating": 1}).json()["ok"])
        dash = self.client.get("/dashboard?days=7").json()
        for key in ("totals", "per_day", "tier_mix", "step_avg_ms", "budget"):
            self.assertIn(key, dash)
        self.assertGreaterEqual(dash["totals"]["requests"], 1)

    def test_budget_admin(self):
        r = self.client.post("/admin/budget", params={"daily_usd": 50})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["limit_usd"], 50)
        self.client.post("/admin/budget", params={"daily_usd": 0})

    def test_evaluation_run_in_background(self):
        self.assertIn("golden_set", self.client.get("/eval/datasets").json()["datasets"])
        started = self.client.post("/eval/run", json={"llm": "mock", "kb": "sample", "limit": 3, "baselines": False})
        self.assertEqual(started.status_code, 200, started.text)
        deadline = time.time() + 60
        status = {}
        while time.time() < deadline:
            status = self.client.get("/eval/status").json()
            if not status["running"]:
                break
            time.sleep(0.2)
        self.assertIsNone(status.get("error"), status)
        run_id = status["run_id"]
        self.assertTrue(run_id)
        self.assertEqual(self.client.get(f"/eval/runs/{run_id}").json()["items_count"], 3)
        self.assertTrue(any(r["run_id"] == run_id for r in self.client.get("/eval/runs").json()["runs"]))
        self.assertEqual(self.client.get("/eval/runs/..%2Fsecrets").status_code, 404)


class DefaultUserTests(unittest.TestCase):
    """Requests without X-User-Id: the demo user by default, anonymous when the default is empty."""

    @unittest.skipIf(TestClient is None, NO_CLIENT)
    def test_empty_default_user_is_anonymous(self):
        from neuroroute.api import deps

        with mock.patch.object(deps, "DEFAULT_USER_ID", ""):
            user = deps.current_user(x_user_id=None, x_user_role=None)
        self.assertFalse(user.authenticated)
        self.assertIsNone(user.id)
        with mock.patch.object(deps, "DEFAULT_USER_ID", "u1"):
            self.assertEqual(deps.current_user(x_user_id=None, x_user_role=None).id, "u1")


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(TestClient is None, NO_CLIENT)
class CorsTests(unittest.TestCase):
    """The page on Vercel calls the API on EC2, so the API must allow that origin (and only it)."""

    def setUp(self):
        from fastapi import FastAPI

        from neuroroute.api.app import enable_cors

        self.site = "https://app.example.com"
        demo = FastAPI()
        demo.get("/config")(lambda: {"ok": True})
        enable_cors(demo, [self.site])
        self.client = TestClient(demo)

    def test_parse_origins(self):
        from neuroroute.api.app import cors_origins

        self.assertEqual(cors_origins(" https://a.com/, https://b.vercel.app ,,"), ["https://a.com", "https://b.vercel.app"])
        self.assertEqual(cors_origins(None), [])

    def test_allowed_origin_preflight_with_custom_headers(self):
        r = self.client.options("/config", headers={
            "Origin": self.site, "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-user-id,x-user-role,x-admin-token"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["access-control-allow-origin"], self.site)
        self.assertIn("X-Admin-Token", r.headers["access-control-allow-headers"])

    def test_other_origin_gets_no_cors_header(self):
        r = self.client.get("/config", headers={"Origin": "https://evil.example"})
        self.assertNotIn("access-control-allow-origin", r.headers)


@unittest.skipIf(TestClient is None, NO_CLIENT)
class ServeUiTests(unittest.TestCase):
    """NEUROROUTE_SERVE_UI=0 turns the API server into API only (the page lives on Vercel)."""

    def test_setting_values(self):
        from neuroroute.api.app import serve_ui

        for on in (None, "", "1", "true", "yes"):
            self.assertTrue(serve_ui(on), on)
        for off in ("0", "false", "No", " off "):
            self.assertFalse(serve_ui(off), off)

    def test_api_only_root_and_no_page_files(self):
        from fastapi import FastAPI

        from neuroroute.api.app import add_api_root

        demo = FastAPI()
        add_api_root(demo)
        client = TestClient(demo)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["service"], "NeuroRoute API")
        self.assertEqual(client.get("/static/index.html").status_code, 404)

    def test_ui_serves_page_and_files(self):
        from fastapi import FastAPI

        from neuroroute.api.app import add_ui

        demo = FastAPI()
        add_ui(demo)
        client = TestClient(demo)
        self.assertIn("text/html", client.get("/").headers["content-type"])
        self.assertEqual(client.get("/static/config.js").status_code, 200)
