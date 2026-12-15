"""Minimal web UI and sensor API (simulates the farmOS screens from Assignment 2).

Login is simulated with ``?uid=`` because the prototype has no Drupal session;
role checks still go through the workflow's access rules.
"""

from __future__ import annotations

from typing import Any

from flask import Flask, abort, jsonify, redirect, render_template_string, request

from smart_alerts.services.workflow import AccessDeniedError, AlertWorkflow

BASE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ title }} | farmOS Smart Alerts (prototype)</title>
<style>
:root{--ink:#1f2a1f;--muted:#5b665b;--leaf:#2f6b3a;--ai:#3d3fa8;--rule:#7a5230;--amber:#a86a00;
--line:#d9ddd5;--bg:#fbfbf8}
body{font-family:system-ui,sans-serif;color:var(--ink);background:var(--bg);margin:0}
header{background:var(--leaf);color:#fff;padding:10px 16px}header a{color:#fff;margin-right:14px}
main{padding:16px;max-width:1100px;margin:auto}table{border-collapse:collapse;width:100%}
th,td{border-bottom:1px solid var(--line);padding:6px;text-align:left;font-size:14px}
.badge{border-radius:10px;padding:1px 8px;color:#fff;font-size:12px}
.ai{background:var(--ai)}.rule{background:var(--rule)}.banner{background:#fff4dc;
border:1px solid var(--amber);padding:8px;margin:8px 0}
</style></head><body><header><b>farmOS Smart Alerts</b> &nbsp;
<a href="/?uid={{ uid }}">Streams</a><a href="/review-queue?uid={{ uid }}">Review Queue</a>
<a href="/model-status?uid={{ uid }}">Model Status</a></header><main>{{ body|safe }}</main>
</body></html>"""

STREAM_PAGE = """<h1>Data stream: {{ s.name }}</h1>
{% if fallback %}<div class="banner">AI scoring is unavailable. Fixed rules are still checking
every reading.</div>{% endif %}
<table><tr><th>Timestamp</th><th>Value</th><th>Check result</th><th>Confidence</th>
<th>Status</th><th>Reasons</th></tr>
{% for r in rows %}<tr><td>{{ r.reading_timestamp }}</td><td>{{ '%.2f'|format(r.value) }}</td>
<td><span class="badge {{ 'ai' if r.source == 'ai' else 'rule' }}">
{{ 'AI' if r.source == 'ai' else 'Rule' }}</span> {{ r.flag }}</td>
<td>{{ '%.0f%%'|format(100*r.confidence) if r.confidence is not none else '-' }}</td>
<td>{{ r.status }}</td><td>{{ r.reasons|join('; ') }}</td></tr>{% endfor %}</table>"""

QUEUE_PAGE = """<h1>Review Queue ({{ rows|length }})</h1><table><tr><th>ID</th><th>Stream</th>
<th>Value</th><th>Confidence</th><th>Reason</th><th></th></tr>
{% for r in rows %}<tr><td>{{ r.id }}</td><td>{{ r.stream_id }}</td><td>{{ r.value }}</td>
<td>{{ '%.0f%%'|format(100*(r.confidence or 0)) }}</td><td>{{ r.reasons|join('; ') }}</td>
<td><form method="post" action="/review/{{ r.id }}?uid={{ uid }}">
<button name="action" value="accept">Confirm real fault</button>
<button name="action" value="reject">Dismiss</button></form></td></tr>{% endfor %}</table>"""


def _uid() -> int:
    try:
        return int(request.args.get("uid", "0"))
    except ValueError:
        return 0


def _page(title: str, body: str) -> str:
    return render_template_string(BASE, title=title, body=body, uid=_uid())


def _register_api(app: Flask, workflow: AlertWorkflow) -> None:
    @app.post("/api/data_stream/<name>/data")
    def post_data(name: str) -> tuple[Any, int]:
        result = workflow.post_reading(
            name,
            request.get_json(silent=True),
            request.headers.get("X-Private-Key"),
            raw_size=request.content_length,
        )
        return jsonify(result.body), result.status_code


def _register_pages(app: Flask, workflow: AlertWorkflow) -> None:
    @app.get("/")
    def index() -> str:
        items = "".join(
            f'<li><a href="/data_stream/{s.name}?uid={_uid()}">{s.name}</a></li>'
            for s in workflow.repo.streams()
        )
        return _page("Streams", f"<h1>Data streams</h1><ul>{items}</ul>")

    @app.get("/data_stream/<name>")
    def stream_page(name: str) -> str:
        stream = workflow.repo.stream(name)
        if stream is None:
            abort(404)
        rows = workflow.repo.results_for_stream(stream.id, limit=50)
        fallback = bool(rows) and rows[0]["source"] == "rule_fallback"
        return _page(
            name, render_template_string(STREAM_PAGE, s=stream, rows=rows, fallback=fallback)
        )


def _register_review(app: Flask, workflow: AlertWorkflow) -> None:
    @app.get("/review-queue")
    def queue() -> str:
        workflow.require_reviewer(_uid(), "open review queue")
        body = render_template_string(QUEUE_PAGE, rows=workflow.repo.review_queue(), uid=_uid())
        return _page("Review Queue", body)

    @app.post("/review/<int:result_id>")
    def review(result_id: int) -> Any:
        data = request.get_json(silent=True) or {}
        action = request.form.get("action") or data.get("action")
        if action == "regenerate":
            outcome = workflow.regenerate(result_id, _uid())
            return jsonify({"new_result_id": outcome.result_id, "event": outcome.event})
        saved = workflow.review(
            result_id,
            _uid(),
            str(action),
            corrected_flag=data.get("corrected_flag") or request.form.get("corrected_flag"),
            note=data.get("note") or request.form.get("note", ""),
        )
        if request.form:
            return redirect(f"/review-queue?uid={_uid()}")
        return jsonify(saved)


def _register_admin(app: Flask, workflow: AlertWorkflow) -> None:
    @app.get("/model-status")
    def model_status() -> str:
        events = workflow.view_logs(_uid())
        models = "".join(
            f"<tr><td>{m['stream_id']}</td><td>{m['algorithm']}</td><td>{m['version']}</td>"
            f"<td>{m['status']}</td></tr>"
            for m in workflow.repo.model_versions()
        )
        recent = "".join(
            f"<tr><td>{e['created']}</td><td>{e['event']}</td><td>{e['latency_ms']}</td>"
            f"<td>{e['message']}</td></tr>"
            for e in events[:20]
        )
        body = (
            "<h1>Model Status</h1><table><tr><th>Stream</th><th>Algorithm</th><th>Version</th>"
            f"<th>Status</th></tr>{models}</table><h2>Recent scoring events</h2><table>"
            f"<tr><th>Time</th><th>Event</th><th>ms</th><th>Message</th></tr>{recent}</table>"
        )
        return _page("Model Status", body)


def create_app(workflow: AlertWorkflow) -> Flask:
    """Build the Flask app around an existing workflow object."""
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 16_384

    @app.errorhandler(AccessDeniedError)
    def denied(exc: AccessDeniedError) -> tuple[Any, int]:
        return jsonify({"error": "access denied"}), 403

    _register_api(app, workflow)
    _register_pages(app, workflow)
    _register_review(app, workflow)
    _register_admin(app, workflow)
    return app
