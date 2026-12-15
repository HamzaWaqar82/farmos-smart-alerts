"""Group G: non-functional and security tests."""

import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest

from smart_alerts.ai.interface import ScorerUnavailableError
from smart_alerts.ai.mock_scorer import MockScorer
from smart_alerts.services.workflow import AccessDeniedError
from tests.conftest import MANAGER, NOW, VIEWER, post, result

ROOT = Path(__file__).resolve().parents[2]
TARGET_P95_MS = 200.0  # REQ-06


def test_tc31_response_time_target(make_workflow):
    wf = make_workflow()
    post(wf, 21.0)  # first call trains the model; excluded like a warm cache
    times = []
    for i in range(1, 201):
        t0 = time.perf_counter()
        post(wf, 21.0, ts=NOW + i * 900)
        times.append((time.perf_counter() - t0) * 1000)
    p95 = float(np.percentile(times, 95))
    print(f"\nTC-31 end-to-end post_reading: n=200 mean={np.mean(times):.2f} ms p95={p95:.2f} ms")
    assert p95 <= TARGET_P95_MS


@pytest.mark.parametrize("failing", [False, True])
def test_tc32_concurrent_requests(make_workflow, failing):
    scorer = (
        MockScorer(error=ScorerUnavailableError("down")) if failing else MockScorer(result(0.9))
    )
    wf = make_workflow(scorer=scorer)
    with ThreadPoolExecutor(max_workers=25) as pool:
        codes = list(pool.map(lambda i: post(wf, 21.0, ts=NOW + i).status_code, range(50)))
    assert codes == [201] * 50
    rows = [wf.repo.result(i) for i in range(1, 51)]
    reading_ids = [r["reading_id"] for r in rows]
    assert len(set(reading_ids)) == 50  # no lost or duplicated results
    expected = "rule_fallback" if failing else "ai"
    assert {r["source"] for r in rows} == {expected}


SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    # value must not start with "test-": the documented allowlist for throw-away test keys
    re.compile(
        r"(?i)(api[_-]?key|secret|password|token)\s*[:=]\s*['\"](?!test-)[A-Za-z0-9/+_\-]{16,}['\"]"
    ),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
]


def test_tc33_no_secrets_in_repository_or_history():
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout
    history = subprocess.run(
        ["git", "log", "-p", "--all"], cwd=ROOT, capture_output=True, text=True
    ).stdout
    texts = [history] + [
        (ROOT / f).read_text(errors="ignore") for f in files.split() if (ROOT / f).suffix != ".docx"
    ]
    allow = [
        line.split("#")[0].strip()
        for line in (ROOT / ".secrets-allowlist").read_text().splitlines()
        if line.split("#")[0].strip()
    ]
    hits = [
        m.group(0)
        for p in SECRET_PATTERNS
        for t in texts
        for m in p.finditer(t)
        if not any(value in m.group(0) for value in allow)
    ]
    assert hits == []
    assert ".env" in (ROOT / ".gitignore").read_text().split()
    assert ".env" not in files.split()


def test_tc34_access_control(make_workflow):
    wf = make_workflow(scorer=MockScorer(result=result(0.5)))
    rid = post(wf, 21.0).body["check"]["result_id"]
    with pytest.raises(AccessDeniedError):
        wf.view_logs(VIEWER)
    with pytest.raises(AccessDeniedError):
        wf.review(rid, VIEWER, "accept")
    with pytest.raises(AccessDeniedError):
        wf.review(rid, 999, "accept")
    denied = [e for e in wf.repo.events() if e["event"] == "access_denied"]
    assert len(denied) == 3
    assert wf.repo.result(rid)["review_status"] == "pending"  # nothing overridden
    assert wf.view_logs(MANAGER)
