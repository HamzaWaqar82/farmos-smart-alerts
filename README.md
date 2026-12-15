# farmOS Smart Sensor Alerts – Assignment 3 prototype

CSE325 Software Construction and Development, COMSATS University Islamabad.
Group: Hafsa Ayesha (CIIT/FA23-BSE-035/ISB) and Hamza Waqar (CIIT/FA23-BSE-037/ISB).

This repository is a working, reproducible prototype of the AI component designed in
Assignments 1 and 2: unsupervised anomaly detection for farmOS sensor data-stream
alerts. It is a **faithful Python simulation** of the farmOS data-stream workflow
(sensor POST → validation → storage → fixed numeric rule → hysteresis → e-mail), with
the new *Unusual reading (AI)* condition added behind an adapter interface, a fallback
to the fixed rule, a human review queue and structured logging.

## Folder structure

```
src/smart_alerts/
  ai/         AI component: Scorer interface, seasonal baseline (primary), Isolation Forest
              (shadow), HTTP adapter + local scoring service, null and mock adapters, factory
  rules/      deterministic business rules: input validation, fixed numeric rule,
              AI output checks, decision table (BR-1..BR-7), notification hysteresis
  data/       data access: SQLite repository (readings, anomaly_result, model_version,
              review_feedback, scoring_event_log, outbox, observation_log)
  config/     settings from environment variables / .env (no secrets in code)
  services/   workflow: AI condition with timeout and fallback, review, JSON logging
  web/        Flask UI and sensor API (Data Stream page, Review Queue, Model Status)
evaluation/   dataset generator and full-scale evaluation (baseline vs AI)
scripts/      demo_run.py (end-to-end run), run_app.py (UI), import_graph.py (coupling)
tests/        unit, integration, system, ai, failure, nonfunctional (TC-01..TC-40)
results/      evaluation outputs (JSON, Markdown summary, error cases, figures)
docs/evidence lint reports, test reports, coverage, demo output, defect evidence
report/       script that builds the Word report
```

## Setup (Python 3.12)

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt     # exact versions are pinned
cp .env.example .env                              # optional; edit values locally
```

With [uv](https://docs.astral.sh/uv/): `uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements-dev.txt`.

## Run

| What | Command |
|---|---|
| All tests with coverage | `.venv/bin/python -m pytest --cov=smart_alerts --cov-report=term-missing` |
| Lint and format check | `.venv/bin/ruff check . && .venv/bin/ruff format --check .` |
| End-to-end demo (real operation, logs) | `.venv/bin/python scripts/demo_run.py` |
| Full-scale evaluation (≈3 min) | `PYTHONPATH=src:. .venv/bin/python -m evaluation.evaluate` |
| Quick evaluation (≈20 s) | `PYTHONPATH=src:. .venv/bin/python -m evaluation.evaluate --quick --out /tmp/quick` |
| Web UI | `.venv/bin/python scripts/run_app.py` then open `http://127.0.0.1:5000/?uid=1` |
| Local scoring service (HTTP provider) | `SMART_ALERTS_SCORER_API_KEY=... PYTHONPATH=src .venv/bin/python -m smart_alerts.ai.service` |
| Coupling analysis | `.venv/bin/python scripts/import_graph.py` |

## Configuration and secrets

All settings are read from `SMART_ALERTS_*` environment variables (see `.env.example`).
`.env` is git-ignored. The scorer URL must be a local or private address; any external
URL is refused at start-up (REQ-12). Test keys are generated at runtime. Swap the AI
provider by changing `SMART_ALERTS_SCORER` (`seasonal`, `iforest`, `http`, `null`) – no
business code changes. Turn the AI off with `SMART_ALERTS_AI_ENABLED=false`.

## Reproducibility

The evaluation data is generated from fixed seeds (validation seed 11, test seeds
101, 202, 303); two runs with the same versions give identical metrics (TC-39).
No external dataset is downloaded.

## Credits

NumPy, scikit-learn (IsolationForest), Flask, pytest, pytest-cov, ruff, matplotlib,
python-docx. The workflow logic is modelled on farmOS 4.x (GPL-2.0-or-later),
https://github.com/farmOS/farmOS. Code was written with help from an AI coding
assistant (Claude); see the AI-assisted coding log in the report.
