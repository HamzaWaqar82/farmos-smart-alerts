"""Start the web UI with a seeded demo stream (development only).

Usage:  python scripts/run_app.py      then open http://127.0.0.1:5000/?uid=1
Users: uid 1 = farm_manager, 2 = farm_worker, 3 = farm_viewer.
The sensor key is printed once at start-up; it is not stored in the repository.
"""

from __future__ import annotations

import math
import secrets
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from smart_alerts.config.settings import Settings  # noqa: E402
from smart_alerts.data.repository import Repository  # noqa: E402
from smart_alerts.rules.notification import Notification  # noqa: E402
from smart_alerts.rules.numeric_condition import NumericCondition  # noqa: E402
from smart_alerts.services.workflow import AlertWorkflow  # noqa: E402
from smart_alerts.web.app import create_app  # noqa: E402


def main() -> None:
    """Seed an in-memory database and serve the UI on 127.0.0.1:5000."""
    settings = Settings.from_env()
    repo = Repository(":memory:")
    for uid, name, role in (
        (1, "manager", "farm_manager"),
        (2, "worker", "farm_worker"),
        (3, "viewer", "farm_viewer"),
    ):
        repo.add_user(uid, name, role)
    key = secrets.token_hex(8)
    stream_id = repo.add_stream("greenhouse_temp", key, -40, 70, "C")
    now = int(time.time()) // 900 * 900
    rows = []
    for i in range(11 * 96, 0, -1):
        t = now - i * 900
        hour = (t % 86_400) / 3600
        rows.append((t, round(20 + 5 * math.sin(2 * math.pi * (hour - 9) / 24), 2)))
    repo.insert_readings(stream_id, rows)
    wf = AlertWorkflow(settings, repo=repo)
    wf.notifications = [
        Notification(
            "greenhouse_alerts",
            "greenhouse_temp",
            [NumericCondition("<", 5), NumericCondition(">", 35)],
            use_ai=True,
        )
    ]
    print(f"Sensor key for greenhouse_temp (this run only): {key}")
    print(
        "Example: curl -X POST http://127.0.0.1:5000/api/data_stream/greenhouse_temp/data "
        f"-H 'X-Private-Key: {key}' -H 'Content-Type: application/json' "
        f'-d \'{{"greenhouse_temp": 31.5, "timestamp": {now}}}\''
    )
    create_app(wf).run(host="127.0.0.1", port=5000)


if __name__ == "__main__":
    main()
