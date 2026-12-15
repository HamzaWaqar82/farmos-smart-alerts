"""One complete run of a real operation, from sensor input to final result.

Starts the local scoring service (the HTTP provider), seeds 11 days of history,
posts readings through the same code path the web API uses, stops the service
to show the fallback, and lets a reviewer confirm an alert. Prints every
response, the stored rows and the JSON log lines.

Usage:  python scripts/demo_run.py
"""

from __future__ import annotations

import json
import math
import secrets
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from smart_alerts.ai.http_scorer import HttpScorer  # noqa: E402
from smart_alerts.ai.iforest import IsolationForestScorer  # noqa: E402
from smart_alerts.ai.seasonal import SeasonalBaselineScorer  # noqa: E402
from smart_alerts.ai.service import start_service  # noqa: E402
from smart_alerts.config.settings import Settings  # noqa: E402
from smart_alerts.data.repository import Repository  # noqa: E402
from smart_alerts.rules.notification import Notification  # noqa: E402
from smart_alerts.rules.numeric_condition import NumericCondition  # noqa: E402
from smart_alerts.services.logging_setup import configure_logging  # noqa: E402
from smart_alerts.services.workflow import AlertWorkflow  # noqa: E402

DAY = 86_400
START = 1_767_225_600  # 2026-01-01 00:00 UTC
NOW = START + 11 * DAY + 2 * 3600  # 02:00 on day 12


def history() -> list[tuple[int, float]]:
    """Eleven days of a greenhouse temperature cycle (warm afternoons, cool nights)."""
    rows = []
    for i in range(11 * 96 + 8):
        t = START + i * 900
        hour = (t % DAY) / 3600
        rows.append(
            (t, round(20 + 5 * math.sin(2 * math.pi * (hour - 9) / 24) + 0.2 * math.sin(i), 3))
        )
    return rows


def show(title: str, payload: object) -> None:
    """Print a titled JSON block."""
    print(f"\n=== {title} ===")
    print(json.dumps(payload, indent=2, default=str))


def main() -> None:
    """Run the demo."""
    api_key = secrets.token_hex(16)  # generated for this run only
    sensor_key = secrets.token_hex(8)
    tmp = Path(tempfile.mkdtemp(prefix="smart_alerts_demo_"))
    model = SeasonalBaselineScorer(k=4.0)
    server = start_service(model, api_key)
    url = f"http://127.0.0.1:{server.server_port}"
    settings = Settings(
        scorer="http",
        shadow_scorer="iforest",
        scorer_url=url,
        scorer_api_key=api_key,
        db_path=str(tmp / "demo.db"),
        log_path=str(tmp / "demo.log"),
        timeout_s=0.2,
    )
    repo = Repository(settings.db_path)
    repo.add_user(1, "Hafsa", "farm_manager")
    repo.add_user(2, "Hamza", "farm_worker")
    stream_id = repo.add_stream("greenhouse_temp", sensor_key, -40, 70, "C")
    hist = history()
    repo.insert_readings(stream_id, hist)
    model.fit("greenhouse_temp", hist)  # training job: fit on the stored history
    wf = AlertWorkflow(
        settings,
        repo=repo,
        scorer=HttpScorer(url, api_key, settings.timeout_s),
        shadow_scorer=IsolationForestScorer(),
        logger=configure_logging(settings.log_path, [api_key, sensor_key]),
        clock=lambda: NOW,
    )
    wf.notifications = [
        Notification(
            "greenhouse_alerts",
            "greenhouse_temp",
            [NumericCondition("<", 5), NumericCondition(">", 35)],
            emails=["farmer@example.org"],
            use_ai=True,
        )
    ]
    print(f"Scoring service: {url} (provider=http, shadow=iforest)")
    print(f"History: {len(hist)} readings over 11 days; reading time 02:00 UTC")

    steps = [
        ("1. Normal night reading 15.9 C", {"greenhouse_temp": 15.9, "timestamp": NOW}),
        (
            "2. Night-time high 27.5 C (inside the 5-35 C rule, abnormal for 02:00)",
            {"greenhouse_temp": 27.5, "timestamp": NOW + 900},
        ),
        (
            "3. Invalid payload (text instead of a number)",
            {"greenhouse_temp": "hot", "timestamp": NOW + 1200},
        ),
    ]
    results = []
    for title, body in steps:
        res = wf.post_reading("greenhouse_temp", body, sensor_key)
        results.append(res)
        show(f"{title} -> HTTP {res.status_code}", res.body)

    server.shutdown()
    server.server_close()
    print("\n--- scoring service stopped (failure injection) ---")
    for title, value, offset in (
        ("4. Normal 15.6 C with the AI service down", 15.6, 1800),
        ("5. 38.4 C with the AI service down (fixed rule breached)", 38.4, 2700),
    ):
        res = wf.post_reading(
            "greenhouse_temp", {"greenhouse_temp": value, "timestamp": NOW + offset}, sensor_key
        )
        show(f"{title} -> HTTP {res.status_code}", res.body)

    alert_id = results[1].body["check"]["result_id"]
    show(
        "6. Reviewer (farm_worker) confirms the AI alert",
        wf.review(alert_id, 2, "accept", note="Heater thermostat stuck on"),
    )

    show(
        "Outbox (alert e-mails)",
        [{k: o[k] for k in ("label", "subject", "body")} for o in repo.outbox()],
    )
    rows = repo.results_for_stream(stream_id, limit=10)
    show(
        "anomaly_result rows (newest first, shadow rows hidden)",
        [
            {
                k: r[k]
                for k in (
                    "id",
                    "value",
                    "flag",
                    "confidence",
                    "source",
                    "status",
                    "model_version",
                    "latency_ms",
                    "review_status",
                )
            }
            for r in rows
        ],
    )
    show("review_feedback", repo.feedback())
    show(
        "scoring_event_log",
        [
            {k: e[k] for k in ("event", "model_version", "latency_ms", "message")}
            for e in repo.events()
        ],
    )
    print("\n=== JSON log (logs/smart_alerts.log) ===")
    log = Path(settings.log_path).read_text()
    print(log)
    leaked = api_key in log or sensor_key in log
    print(f"Secrets present in log: {leaked}")


if __name__ == "__main__":
    main()
