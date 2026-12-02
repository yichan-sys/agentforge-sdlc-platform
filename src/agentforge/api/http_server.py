"""Zero-dependency HTTP server serving both API routes and static portfolio console."""

from __future__ import annotations

import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict
from urllib.parse import parse_qs, urlparse

from agentforge.api.handlers import APIController


def create_http_server(host: str, port: int, controller: APIController, web_dir: Path) -> ThreadingHTTPServer:
    resolved_web_dir = web_dir.resolve()

    class RequestHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return  # Keep stdout clean for structured JSON trace logs

        def _send_json(self, status: int, data: Dict[str, Any]) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _serve_static(self, rel_path: str) -> None:
            clean = "index.html" if rel_path in ("", "/") else rel_path.lstrip("/")
            candidate = (resolved_web_dir / clean).resolve()
            if resolved_web_dir not in candidate.parents and candidate != resolved_web_dir:
                self.send_error(403, "Forbidden")
                return
            if not candidate.exists() or not candidate.is_file():
                candidate = resolved_web_dir / "index.html"
            ctype, _ = mimetypes.guess_type(str(candidate))
            content = candidate.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path.startswith("/api/"):
                query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
                status, data = controller.handle("GET", parsed.path, query)
                self._send_json(status, data)
                return
            self._serve_static(parsed.path)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if not parsed.path.startswith("/api/"):
                self._send_json(404, {"error": "Not found"})
                return
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw_body.decode("utf-8"))
            except json.JSONDecodeError:
                self._send_json(400, {"error": "Invalid JSON body"})
                return
            query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
            status, data = controller.handle("POST", parsed.path, query, body)
            self._send_json(status, data)

    return ThreadingHTTPServer((host, port), RequestHandler)
