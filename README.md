# LLM Log Analyzer

LLM-powered log analysis and alerting platform with FastAPI, Triton, Milvus-style retrieval, and LLM-backed analysis.

## What it does
- Ingests and analyzes log messages through a secured API
- Classifies logs and enriches them with similar historical incidents
- Produces structured LLM analysis and alert records
- Exposes health, logs, alerts, and model management endpoints

## Security posture
This repository is prepared for public release with placeholder environment values only.

Before publishing, review the checklist in [docs/public_release_checklist.md](docs/public_release_checklist.md).

## Setup
1. Copy `.env.example` to `.env`.
2. Fill in the placeholder values.
3. Install dependencies from `requirements.txt` and `requirements-dev.txt`.
4. Run the test suite.

## Tests
```bash
pytest -q
```

## API surface
- `GET /health`
- `POST /api/v1/logs/analyze`
- `GET /api/v1/logs`
- `GET /api/v1/logs/{log_id}`
- `GET /api/v1/alerts`
- `PATCH /api/v1/alerts/{alert_id}`
- `GET /api/v1/alerts/{alert_id}`
- `GET /api/v1/model/status`
- `POST /api/v1/model/retrain`

## Release notes
If you plan to make the repository public, verify that no real secrets, credentials, or private endpoints remain in the tree, commit history, or issue attachments.
