"""Automated unit + HTTP smoke tests for fetch-agent/."""

from __future__ import annotations

import asyncio
import io
import json
import os
import threading
import time
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from unittest.mock import patch

import agent
import fetch_users_ping
import jobs

_MOCK_JOBS = [
    {
        "id": f"j{i}",
        "title": title,
        "company": {"display_name": f"Company {i}"},
        "location": {"display_name": "Manchester, Greater Manchester"},
        "salary_min": 30000 + i * 1000,
        "salary_max": 40000 + i * 1000,
        "salary_is_predicted": "0",
        "redirect_url": f"https://www.adzuna.co.uk/jobs/land/ad/j{i}",
        "description": desc,
        "created": "2026-12-01T10:00:00Z",
    }
    for i, (title, desc) in enumerate(
        [
            ("Data Analyst", "SQL and Python reporting with Tableau dashboards."),
            ("Junior Data Analyst", "Excel, SQL and stakeholder reporting."),
            ("BI Analyst", "Power BI and SQL, Tableau a plus."),
            ("Data Analyst (Marketing)", "Python, Google Analytics and SQL."),
            ("Reporting Analyst", "Excel and SQL; Tableau desirable."),
            ("Insight Analyst", "Python and statistics, Tableau."),
        ],
        start=1,
    )
]
_MOCK_SCORES = json.dumps(
    [
        {"id": "j1", "score": 92, "why": "Uses SQL and Python daily", "missing": ["Tableau"]},
        {"id": "j4", "score": 85, "why": "Python and SQL for marketing data", "missing": []},
        {"id": "j3", "score": 70, "why": "SQL reporting", "missing": ["Power BI"]},
        {"id": "j2", "score": 66, "why": "SQL reporting", "missing": ["Excel"]},
        {"id": "j5", "score": 60, "why": "SQL reporting", "missing": ["Tableau"]},
        {"id": "j6", "score": 55, "why": "Python analysis", "missing": ["Tableau"]},
    ]
)


class _MockServer:
    def __init__(self) -> None:
        self.ingest_calls: list[dict] = []
        self.llm_calls: list[dict] = []
        self.adzuna_calls: list[str] = []
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:
                return

            def do_GET(self) -> None:
                if self.path.startswith("/v1/api/jobs/gb/search/1"):
                    parent.adzuna_calls.append(self.path)
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"results": _MOCK_JOBS}).encode("utf-8"))
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8")
                body = json.loads(raw or "{}")

                if self.path == "/api/v1/public/users":
                    parent.ingest_calls.append(
                        {
                            "ingest_key": self.headers.get("X-MS-Ingest-Key"),
                            "body": body,
                            "raw": raw,
                        }
                    )
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"ok": true}')
                    return

                if self.path == "/v1/chat/completions":
                    parent.llm_calls.append(
                        {
                            "auth": self.headers.get("Authorization"),
                            "body": body,
                        }
                    )
                    reply = {
                        "model": body.get("model"),
                        "choices": [
                            {
                                "message": {
                                    "content": _MOCK_SCORES
                                }
                            }
                        ],
                    }
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(reply).encode("utf-8"))
                    return

                self.send_response(404)
                self.end_headers()

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


class FetchAgentSmokeTests(unittest.TestCase):
    def setUp(self) -> None:
        agent.reset_history()
        jobs.clear_cache()
        self.mock = _MockServer()
        self._orig_env = dict(os.environ)
        os.environ["NEBIUS_API_KEY"] = "test-nebius-key"
        os.environ["NEBIUS_BASE_URL"] = f"{self.mock.base_url}/v1"
        os.environ["NEBIUS_MODEL_ID"] = "meta-llama/Meta-Llama-3.1-8B-Instruct"

        os.environ["MS_USERS_ENDPOINT"] = f"{self.mock.base_url}/api/v1/public/users"
        os.environ["MS_PROJECT_ID"] = "proj_fetch_smoke"
        os.environ["MS_INGEST_KEY"] = "test-ingest-key"

        os.environ["ADZUNA_APP_ID"] = "test-adzuna-id"
        os.environ["ADZUNA_APP_KEY"] = "test-adzuna-key"
        os.environ["ADZUNA_BASE_URL"] = f"{self.mock.base_url}/v1/api/jobs"

    def tearDown(self) -> None:
        self.mock.close()
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_end_to_end_query_and_telemetry(self) -> None:
        sender = "agent1qtestuser0001"
        # asyncio.run waits for the telemetry executor during shutdown.
        with self.assertLogs("shipmas.fetch_agent", level="INFO") as logs:
            reply = asyncio.run(
                agent.handle_user_query(
                    "Data analyst jobs in Manchester, SQL and Python",
                    sender=sender,
                    sla_seconds=5.0,
                )
            )
        self.assertIn("### Job Elf", reply)
        self.assertIn("Uses SQL and Python daily", reply)  # LLM output reached the reply
        log = "\n".join(logs.output)
        # telemetry (status, model, scanned count) goes to the log, never into the user's chat
        self.assertIn("meta-llama/Meta-Llama-3.1-8B-Instruct", log)
        self.assertIn("status: completed", log)
        self.assertIn("scanned 6 live jobs", log)
        self.assertNotIn("status:", reply)
        self.assertIn("Checked 6 live jobs today", reply)
        self.assertEqual(len(self.mock.adzuna_calls), 1)
        self.assertIn("where=Manchester", self.mock.adzuna_calls[0])

        self.assertEqual(len(self.mock.ingest_calls), 1)
        ping = self.mock.ingest_calls[0]
        self.assertNotIn(sender, ping["raw"])
        self.assertEqual(ping["ingest_key"], "test-ingest-key")
        self.assertEqual(
            ping["body"],
            {
                "project_id": "proj_fetch_smoke",
                "channel": "fetch",
                "hashed_person_id": "u_a0eb0eec4d4e80f19fc410b5",
            },
        )
        self.assertEqual(len(self.mock.llm_calls), 1)
        self.assertEqual(
            self.mock.llm_calls[0]["body"]["model"],
            "meta-llama/Meta-Llama-3.1-8B-Instruct",
        )

        # Follow-up turn from same sender must use prior context (per-sender state):
        # "more" answers from the saved search without re-querying Adzuna or the LLM. The first reply showed the
        # top 3; "more" shows the remaining 70%+ match and never pads with sub-70% jobs (Junior Data Analyst, 66%).
        first_titles = {"Data Analyst", "Data Analyst (Marketing)", "BI Analyst"}
        follow_up = asyncio.run(
            agent.handle_user_query(
                "more",
                sender=sender,
                sla_seconds=5.0,
                track_usage=False,
            )
        )
        self.assertIn("### Job Elf", follow_up)
        self.assertIn("Next 1", follow_up)  # the first reply showed the top 3; 'more' shows the last good one
        self.assertNotIn("Junior Data Analyst", follow_up)
        for title in first_titles:
            self.assertNotIn(f"**{title}**", follow_up)
        self.assertEqual(len(self.mock.llm_calls), 1)
        self.assertEqual(len(self.mock.adzuna_calls), 1)
        self.assertEqual(len(agent._get_history(sender)), 4)

    def test_openai_fallback_when_nebius_unset_or_placeholder(self) -> None:
        os.environ["NEBIUS_API_KEY"] = "your-nebius-api-key"
        os.environ["NEBIUS_MODEL_ID"] = "your-active-nebius-model-id"
        os.environ["OPENAI_API_KEY"] = "test-openai-key"
        os.environ["OPENAI_BASE_URL"] = f"{self.mock.base_url}/v1"
        os.environ["OPENAI_MODEL"] = "gpt-4o-mini"
        os.environ["AGENT_SLA_SECONDS"] = ""  # blank env must not crash

        with self.assertLogs("shipmas.fetch_agent", level="INFO") as logs:
            reply = asyncio.run(
                agent.handle_user_query(
                    "Data analyst jobs in Manchester, SQL and Python",
                    sender="agent1qopenaiuser",
                    track_usage=False,
                )
            )
        self.assertIn("### Job Elf", reply)
        self.assertIn("status: completed", "\n".join(logs.output))
        self.assertIn("gpt-4o-mini", "\n".join(logs.output))
        self.assertEqual(self.mock.llm_calls[0]["auth"], "Bearer test-openai-key")
        self.assertEqual(self.mock.llm_calls[0]["body"]["model"], "gpt-4o-mini")

    def test_session_control_frames_extract_empty_text_and_skip_telemetry(self) -> None:
        frames = [
            SimpleNamespace(type="start-session"),
            SimpleNamespace(type="end-session"),
            SimpleNamespace(type="text", text="   "),
        ]
        self.assertEqual(agent.extract_user_text(frames), "")
        reply = asyncio.run(agent.handle_user_query("   ", sender="agent1qempty", track_usage=True))
        self.assertEqual(reply, "")
        self.assertEqual(self.mock.ingest_calls, [])

    def test_placeholder_seed_detection(self) -> None:
        self.assertTrue(agent.is_placeholder_seed(""))
        self.assertTrue(agent.is_placeholder_seed("replace-with-a-unique-random-seed-phrase"))
        self.assertFalse(agent.is_placeholder_seed("9f86d081884c7d659a2feaa0c55ad015"))

    def test_sla_timeout_guard_returns_fast_fallback(self) -> None:
        async def slow_worker(_prompt: str) -> dict:
            await asyncio.sleep(2.0)
            return {"text": "too late", "model": "slow", "latency_ms": 2000}

        started = time.perf_counter()
        with self.assertLogs("shipmas.fetch_agent", level="INFO") as logs:
            reply = asyncio.run(
                agent.handle_user_query(
                    "Slow request",
                    sender="agent1qslowtest",
                    sla_seconds=0.15,
                    worker=slow_worker,
                    track_usage=False,
                )
            )
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 0.8)
        self.assertIn("Fast Fallback (SLA Guard Triggered)", reply)
        self.assertIn("status: fallback_timeout", "\n".join(logs.output))

    def test_telemetry_never_raises_on_network_failure(self) -> None:
        with patch("urllib.request.urlopen", side_effect=OSError("unreachable")) as request:
            fetch_users_ping._post_ping("agent1qunreachable")
        request.assert_called_once()

    def test_local_test_cli_does_not_track(self) -> None:
        output = io.StringIO()
        with (
            patch("sys.argv", ["agent.py", "--local-test", "Data analyst jobs in Manchester, SQL and Python"]),
            redirect_stdout(output),
            self.assertLogs("shipmas.fetch_agent", level="INFO") as logs,
        ):
            agent.main()
        self.assertIn("### Job Elf", output.getvalue())
        self.assertIn("status: completed", "\n".join(logs.output))
        self.assertEqual(len(self.mock.llm_calls), 1)
        self.assertEqual(self.mock.ingest_calls, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
