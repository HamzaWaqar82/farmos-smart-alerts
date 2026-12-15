"""Local scoring service: a small HTTP wrapper around the seasonal model.

Run with ``python -m smart_alerts.ai.service``. It binds to 127.0.0.1 only and
requires the ``X-Api-Key`` header to match ``SMART_ALERTS_SCORER_API_KEY``.
"""

from __future__ import annotations

import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from smart_alerts.ai.interface import NotEnoughDataError, Scorer, ScoreRequest
from smart_alerts.ai.seasonal import SeasonalBaselineScorer


def make_handler(scorer: Scorer, api_key: str) -> type[BaseHTTPRequestHandler]:
    """Create a request handler class bound to one scorer and key."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:  # silence default stderr log
            return

        def _reply(self, code: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802 (name required by BaseHTTPRequestHandler)
            supplied = self.headers.get("X-Api-Key", "")
            if not api_key or not hmac.compare_digest(supplied, api_key):
                self._reply(401, {"error": "unauthorised"})
                return
            if self.path != "/score":
                self._reply(404, {"error": "not_found"})
                return
            length = int(self.headers.get("Content-Length", "0"))
            try:
                data = json.loads(self.rfile.read(length))
                request = ScoreRequest(
                    stream=str(data["stream"]),
                    timestamp=int(data["timestamp"]),
                    value=float(data["value"]),
                    history=[(int(t), float(v)) for t, v in data.get("history", [])],
                )
            except (KeyError, TypeError, ValueError):
                self._reply(400, {"error": "bad_request"})
                return
            try:
                result = scorer.score(request)
            except NotEnoughDataError as exc:
                self._reply(422, {"error": "no_model", "detail": str(exc)})
                return
            self._reply(
                200,
                {
                    "flag": result.flag,
                    "score": result.score,
                    "cutoff": result.cutoff,
                    "confidence": result.confidence,
                    "reasons": list(result.reasons),
                    "model_version": result.model_version,
                },
            )

    return Handler


def start_service(
    scorer: Scorer, api_key: str, host: str = "127.0.0.1", port: int = 0
) -> ThreadingHTTPServer:
    """Start the service in a daemon thread and return the server (port 0 = any free port)."""
    server = ThreadingHTTPServer((host, port), make_handler(scorer, api_key))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main() -> None:
    """Entry point: serve forever on 127.0.0.1:8765."""
    key = os.environ.get("SMART_ALERTS_SCORER_API_KEY", "")
    if not key:
        raise SystemExit("Set SMART_ALERTS_SCORER_API_KEY before starting the service.")
    k = float(os.environ.get("SMART_ALERTS_SENSITIVITY_K", "4.0"))
    server = ThreadingHTTPServer(("127.0.0.1", 8765), make_handler(SeasonalBaselineScorer(k), key))
    print("scoring service on http://127.0.0.1:8765")
    server.serve_forever()


if __name__ == "__main__":
    main()
