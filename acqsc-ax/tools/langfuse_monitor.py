"""Standalone loopback monitor: python tools/langfuse_monitor.py --port 8766.

No agent, Redis, LLM or Langfuse project credentials are needed locally.
The browser's Authorization header is forwarded only to an allowed HTTPS host.
"""

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import httpx

HTML = Path(__file__).resolve().parents[1] / "static" / "langfuse_monitor.html"
DEFAULT_HOST = "t-gbe.samsungcard.biz"
PARAMS = {"userId", "sessionId", "fromTimestamp", "toTimestamp", "page", "limit", "traceId"}


def relay(payload, authorization, allowed_hosts):
    """Return upstream status and JSON; never follow redirects or log credentials."""
    if not isinstance(payload, dict):
        return 400, {"detail": "요청 본문은 JSON 객체여야 합니다."}
    target, params = payload.get("url"), payload.get("params")
    if not isinstance(target, str) or not isinstance(params, dict):
        return 400, {"detail": "url과 params가 필요합니다."}
    try:
        url = urlsplit(target)
        valid = (url.scheme == "https" and url.hostname in allowed_hosts
                 and url.port in (None, 443) and not url.username and not url.password
                 and not url.fragment and not url.query
                 and url.path.endswith("/langfuse/traces"))
    except ValueError:
        valid = False
    if not valid:
        return 400, {"detail": "허용된 HTTPS 서버의 /langfuse/traces URL만 중계합니다. 다른 호스트는 실행 시 --allow-host로 지정하세요."}
    if set(params) - PARAMS or any(not isinstance(v, (str, int, float)) or isinstance(v, bool) for v in params.values()):
        return 400, {"detail": "지원하지 않는 조회 파라미터입니다."}
    if not str(params.get("userId", "")).strip():
        return 400, {"detail": "userId는 필수입니다."}
    if len(authorization) > 16384 or "\r" in authorization or "\n" in authorization:
        return 400, {"detail": "Authorization 형식이 올바르지 않습니다."}
    headers = {"Accept": "application/json"}
    if authorization:
        headers["Authorization"] = authorization
    try:
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            response = client.get(target, params=params, headers=headers)
        if 300 <= response.status_code < 400:
            return 502, {"detail": "대상 서버가 리다이렉트를 반환했습니다. 최종 API 주소를 입력하세요."}
        try:
            data = response.json()
        except ValueError:
            return 502, {"detail": f"대상 서버가 JSON이 아닌 응답을 반환했습니다 (HTTP {response.status_code})."}
        return response.status_code, data
    except httpx.TimeoutException:
        return 504, {"detail": "Python 중계에서 대상 서버 요청이 30초를 초과했습니다."}
    except httpx.RequestError:
        return 502, {"detail": "Python 중계에서 대상 서버에 연결하지 못했습니다. 네트워크·VPN·인증서 설정을 확인하세요."}


def make_handler(allowed_hosts):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass  # No query strings, tokens or response bodies in access logs.

        def local_request(self):
            valid_hosts = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
            host = self.headers.get("Host", "")
            origin = self.headers.get("Origin")
            return host in valid_hosts and (origin is None or origin == f"http://{host}")

        def respond(self, status, payload, content_type="application/json; charset=utf-8"):
            body = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            if not self.local_request():
                return self.respond(403, {"detail": "로컬 화면에서만 사용할 수 있습니다."})
            if urlsplit(self.path).path not in ("/", "/langfuse/monitor", "/langfuse_monitor.html"):
                return self.respond(404, {"detail": "Not found"})
            html = HTML.read_text(encoding="utf-8").replace(
                "<script>", '<script>globalThis.MONITOR_PROXY_PATH="/monitor-proxy";</script><script>', 1)
            self.respond(200, html.encode("utf-8"), "text/html; charset=utf-8")

        def do_POST(self):
            if not self.local_request():
                return self.respond(403, {"detail": "다른 출처의 중계 요청은 허용하지 않습니다."})
            if self.path != "/monitor-proxy":
                return self.respond(404, {"detail": "Not found"})
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                return self.respond(415, {"detail": "application/json 요청이 필요합니다."})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 65536:
                    return self.respond(413, {"detail": "요청 크기가 올바르지 않습니다."})
                payload = json.loads(self.rfile.read(size))
            except (ValueError, UnicodeError):
                return self.respond(400, {"detail": "JSON 요청 형식이 올바르지 않습니다."})
            status, data = relay(payload, self.headers.get("Authorization", ""), allowed_hosts)
            self.respond(status, data)

    return Handler


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--allow-host", action="append", default=[])
    args = parser.parse_args()
    hosts = {DEFAULT_HOST, *(host.lower() for host in args.allow_host)}
    with ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(hosts)) as server:
        print(f"Monitor: http://localhost:{server.server_port}/langfuse/monitor", flush=True)
        print("Stop: Ctrl+C", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
