import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

import httpx

spec = importlib.util.spec_from_file_location("monitor_proxy", Path("tools/langfuse_monitor.py"))
proxy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proxy)


class ProxyTests(unittest.TestCase):
    def setUp(self):
        self.payload = {"url": f"https://{proxy.DEFAULT_HOST}/api/gateway/code_serving/170/691/langfuse/traces",
                        "params": {"userId": "TEST", "fromTimestamp": "2026-10-20T09:00:00+09:00", "traceId": "trace-1"}}
        self.hosts = {proxy.DEFAULT_HOST}

    def test_forwards_headers_params_and_upstream_json_status(self):
        original = httpx.Client
        calls = []
        def handle(request):
            calls.append(request)
            return httpx.Response(401, json={"detail": "expired"})
        with patch.object(proxy.httpx, "Client", side_effect=lambda **kw: original(**kw, transport=httpx.MockTransport(handle))):
            status, data = proxy.relay(self.payload, "Bearer TEST-TOKEN", self.hosts)
        self.assertEqual(status, 401)
        self.assertEqual(data, {"detail": "expired"})
        self.assertEqual(calls[0].method, "GET")
        self.assertEqual(calls[0].headers["Authorization"], "Bearer TEST-TOKEN")
        self.assertEqual(calls[0].url.params["fromTimestamp"], "2026-10-20T09:00:00+09:00")
        self.assertEqual(calls[0].url.params["traceId"], "trace-1")

    def test_rejects_other_hosts_credentials_and_local_targets(self):
        with patch.object(proxy.httpx, "Client") as client:
            for url in ["http://127.0.0.1/langfuse/traces", "https://other.test/langfuse/traces",
                        f"https://user:pass@{proxy.DEFAULT_HOST}/langfuse/traces"]:
                status, _ = proxy.relay({**self.payload, "url": url}, "", self.hosts)
                self.assertEqual(status, 400)
            client.assert_not_called()

    def test_redirect_and_timeout(self):
        original = httpx.Client
        def handle(request):
            return httpx.Response(302, headers={"Location": "https://other.test"})
        with patch.object(proxy.httpx, "Client", side_effect=lambda **kw: original(**kw, transport=httpx.MockTransport(handle))):
            self.assertEqual(proxy.relay(self.payload, "", self.hosts)[0], 502)
        with patch.object(proxy.httpx, "Client", side_effect=httpx.ReadTimeout("secret")):
            status, body = proxy.relay(self.payload, "", self.hosts)
            self.assertEqual(status, 504)
            self.assertNotIn("secret", str(body))

    def test_local_server_injects_proxy_and_blocks_foreign_origin(self):
        from http.server import ThreadingHTTPServer
        from threading import Thread
        from http.client import HTTPConnection
        import json
        server = ThreadingHTTPServer(("127.0.0.1", 0), proxy.make_handler(self.hosts))
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        connection = HTTPConnection("127.0.0.1", server.server_port)
        try:
            connection.request("GET", "/langfuse/monitor")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertIn(b'MONITOR_PROXY_PATH="/monitor-proxy"', response.read())
            connection.request("POST", "/monitor-proxy", json.dumps(self.payload),
                               {"Origin": "https://other.test", "Content-Type": "application/json"})
            response = connection.getresponse()
            self.assertEqual(response.status, 403)
            response.read()
            with patch.object(proxy, "relay", return_value=(200, {"data": [], "meta": {}})) as relay:
                connection.request("POST", "/monitor-proxy", json.dumps(self.payload),
                                   {"Content-Type": "application/json", "Authorization": "Bearer TEST"})
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                response.read()
                self.assertEqual(relay.call_args.args[1], "Bearer TEST")
        finally:
            connection.close()
            server.shutdown()
            server.server_close()
            worker.join()
