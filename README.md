# NexusIQ — production-oriented RAG MVP

NexusIQ is a multi-tenant knowledge assistant for teams. Members upload PDF, DOCX, TXT, or Markdown files; the system stores originals, extracts page-aware text, indexes chunks, and answers questions with citations. High-impact actions pause for a human decision. This repository is a deployable MVP foundation, not a claim of enterprise compliance.

## What is included

- `docs/blueprint.md`: product requirements, journeys, threat model, architecture, schema, API, evaluation, deployment, and a 15-day plan.
- `backend/`: FastAPI service, SQL migrations, ingestion and Qdrant hybrid retrieval, provider fallback, LangGraph workflow, Docker setup.
- `frontend/`: small working React/Vite UI for upload, document status, chat, citations, and approvals.
- `infra/`: local compose stack and Render blueprint (managed external Qdrant/object storage still required).

## Local run

Requirements: Python 3.12+ (Python 3.14 works with current packages) and Node 20+. For local development, the API can use SQLite, on-disk Qdrant, local object storage, local embeddings, and mock generation. Copy `.env.example` to `.env`; set `LOCAL_SERVICES=true`, `DATABASE_URL=sqlite:///./nexusiq.db`, and a strong `JWT_SECRET`. No HF token is needed in this local mode. Then:

```bash
docker compose -f infra/compose.yaml up --build
```

API: `http://localhost:8000/docs`; UI: `http://localhost:5173`. Run migrations with `cd backend && .venv/Scripts/alembic upgrade head` (Windows) or `cd backend && alembic upgrade head` (Unix). Create a first workspace and owner using `python -m app.cli bootstrap-owner --email you@example.com --org "Demo"` (prints a one-time password). Log in at the UI. Local embedding models download the first time a document is indexed. Mock mode clearly identifies its non-generative response and is never suitable for deployment.

Use managed Qdrant Cloud and S3-compatible object storage for a remote demo. Never put service-role credentials or provider keys in browser code. `ORG_ID` is derived from the authenticated principal and membership query; clients cannot choose tenant scope.

## Run checks

```bash
cd backend
python -m pip install -e '.[dev]'
pytest
```

```bash
cd frontend
npm install
npm run build
```

The integration suite needs Postgres and Qdrant; unit tests use fakes. The free-tier deployment guide documents cold starts, expiring databases, and non-durable filesystems. See `docs/blueprint.md` before exposing a public instance.

## License and security

Use an appropriate license before publishing. Do not upload sensitive or regulated content to free services. Secrets belong in deployment secret stores. See the threat model and launch checklist in the blueprint.
