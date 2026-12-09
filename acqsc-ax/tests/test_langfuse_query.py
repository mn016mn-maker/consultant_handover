"""필수 사번, 시간대 변환, 페이지 전달 및 외부 오류 경계를 검증한다."""

from datetime import datetime
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.langfuse_query import create_langfuse_query_router


class LangfuseQueryTests(unittest.TestCase):
    def setUp(self):
        self.settings = SimpleNamespace(
            langfuse_public_key="pk-test",
            langfuse_secret_key="sk-test",
            langfuse_host="http://langfuse.internal:3000",
        )
        app = FastAPI()
        app.include_router(create_langfuse_query_router(self.settings))
        self.client = TestClient(app)
        self.calls = []
        self.status = 200
        self.payload = {"data": [{"id": "trace-1", "userId": "S123456"}],
                        "meta": {"page": 1, "totalPages": 1}}
        self.error = None
        original_client = httpx.AsyncClient

        def handler(request):
            self.calls.append(request)
            if self.error:
                raise self.error
            return httpx.Response(self.status, json=self.payload)

        self.patch = patch(
            "app.langfuse_query.httpx.AsyncClient",
            side_effect=lambda **kwargs: original_client(
                **kwargs, transport=httpx.MockTransport(handler)
            ),
        )
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.client.close)

    def test_forwards_raw_employee_session_utc_and_pagination(self):
        response = self.client.get("/langfuse/traces", params={
            "userId": "S123456", "sessionId": "session-a", "page": 2, "limit": 25,
            "fromTimestamp": "2026-10-08T09:00:00+09:00",
            "toTimestamp": "2026-10-08T18:00:00+09:00",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), self.payload)
        self.assertEqual(response.headers["cache-control"], "no-store")
        request = self.calls[0]
        self.assertEqual(request.url.path, "/api/public/traces")
        self.assertEqual(request.url.params["userId"], "S123456")
        self.assertEqual(request.url.params["sessionId"], "session-a")
        self.assertEqual(request.url.params["fromTimestamp"], "2026-10-08T00:00:00+00:00")
        self.assertEqual(request.url.params["toTimestamp"], "2026-10-08T09:00:00+00:00")
        self.assertEqual(request.url.params["page"], "2")
        self.assertEqual(request.url.params["limit"], "25")
        self.assertTrue(request.headers["authorization"].startswith("Basic "))

    def test_employee_only_defaults_to_last_24_hours(self):
        response = self.client.get("/langfuse/traces",
                                   params={"userId": "S123456"})
        self.assertEqual(response.status_code, 200)
        params = self.calls[0].url.params
        duration = datetime.fromisoformat(params["toTimestamp"]) - datetime.fromisoformat(params["fromTimestamp"])
        self.assertEqual(duration.total_seconds(), 86400)
        self.assertNotIn("sessionId", params)

    def test_invalid_queries_do_not_call_langfuse(self):
        invalid = [
            {}, {"userId": " "}, {"userId": "S123456", "limit": 101},
            {"userId": "S123456", "page": 0},
            {"userId": "S123456", "fromTimestamp": "2026-10-08T09:00:00Z"},
            {"userId": "S123456", "fromTimestamp": "2026-10-08T09:00:00",
             "toTimestamp": "2026-10-08T18:00:00"},
            {"userId": "S123456", "fromTimestamp": "2026-10-08T18:00:00Z",
             "toTimestamp": "2026-10-08T09:00:00Z"},
        ]
        for params in invalid:
            with self.subTest(params=params):
                response = self.client.get("/langfuse/traces", params=params)
                self.assertEqual(response.status_code, 422)
        self.assertEqual(self.calls, [])

    def test_upstream_errors_are_safe(self):
        self.status = 401
        self.payload = {"secret": "sensitive-upstream-body"}
        response = self.client.get("/langfuse/traces",
                                   params={"userId": "S123456"})
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["detail"]["upstreamStatus"], 401)
        self.assertNotIn("sensitive-upstream-body", response.text)
        self.error = httpx.ReadTimeout("sensitive-upstream-body")
        response = self.client.get("/langfuse/traces",
                                   params={"userId": "S123456"})
        self.assertEqual(response.status_code, 504)
        self.assertNotIn("sensitive-upstream-body", response.text)

    def test_missing_project_key_and_invalid_response(self):
        self.settings.langfuse_secret_key = None
        response = self.client.get("/langfuse/traces",
                                   params={"userId": "S123456"})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.calls, [])
        self.settings.langfuse_secret_key = "sk-test"
        self.payload = {"data": "invalid"}
        response = self.client.get("/langfuse/traces",
                                   params={"userId": "S123456"})
        self.assertEqual(response.status_code, 502)

    def test_empty_page_is_returned(self):
        self.payload = {"data": [], "meta": {"page": 1, "totalPages": 0}}
        response = self.client.get("/langfuse/traces",
                                   params={"userId": "S123456"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), self.payload)

    def test_detail_includes_observations_and_checks_owner(self):
        self.payload = {"id": "trace-1", "userId": "S123456", "sessionId": "s1",
                        "observations": [{"id": "o1", "input": {"query": "hello"}}]}
        response = self.client.get("/langfuse/traces", params={
            "userId": "S123456", "sessionId": "s1", "traceId": "trace-1"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), self.payload)
        self.assertEqual(self.calls[-1].url.path, "/api/public/traces/trace-1")
        for params in ({"userId": "OTHER"}, {"userId": "S123456", "sessionId": "other"}):
            response = self.client.get("/langfuse/traces", params={**params, "traceId": "trace-1"})
            self.assertEqual(response.status_code, 404)
            self.assertNotIn("hello", response.text)

    def test_detail_missing_malformed_and_path_validation(self):
        self.status = 404
        response = self.client.get("/langfuse/traces", params={"userId": "S123456", "traceId": "missing"})
        self.assertEqual(response.status_code, 404)
        self.status = 200
        response = self.client.get("/langfuse/traces", params={"userId": "S123456", "traceId": "trace-1"})
        self.assertEqual(response.status_code, 502)
        response = self.client.get("/langfuse/traces", params={"userId": "S123456", "traceId": "../keys"})
        self.assertEqual(response.status_code, 422)

    def test_monitor_serves_without_calling_langfuse(self):
        response = self.client.get("/langfuse/monitor")
        self.assertEqual(response.status_code, 200)
        self.assertIn("langfuse/traces", response.text)
        self.assertEqual(self.calls, [])
