# NexusIQ end-to-end specification

## 1. Product and scope

**Problem.** Small engineering, support, and operations teams need answers across internal handbooks and runbooks, with traceable source passages and tenant isolation. NexusIQ accepts knowledge files and returns evidence-grounded responses; it does not autonomously execute operational actions.

**Personas.** Workspace owner configures users and policy; member uploads approved material and asks questions; reviewer approves a narrow class of externally visible actions; candidate/demo viewer explores a seeded workspace.

**MVP requirements.** Password login; authenticated workspace derived from membership; upload PDF/DOCX/TXT/MD with size/type validation, durable object storage, hash deduplication and status; extraction with page/paragraph location; deterministic overlapping chunks; dense plus lexical hybrid search and RRF fusion; grounded answers with source citations; persisted conversations; approval queue with auditable decisions; health endpoint, structured logs, evaluation fixtures, accessibility-responsive UI.

**Out of scope in 15 days.** SSO/SAML, SCIM, billing, arbitrary tools, web crawling, OCR for scans, multilingual quality guarantees, sub-second streaming, high availability, regulated-data compliance, unbounded tenant customization.

## 2. Journeys and acceptance criteria

1. Owner bootstraps a workspace, receives a one-time password, signs in and sees only that workspace. A user-supplied organization ID is never accepted for scope.
2. Member uploads a document. The original is written to S3-compatible storage before indexing; the UI shows ready/failed. Duplicate bytes within the same tenant return the prior document. Failed vector writes are surfaced and retryable.
3. Member asks a question. The service retrieves within the authenticated tenant, fuses semantic and lexical candidates, optionally reranks, answers only from evidence, and displays citation number, file, page and excerpt. No evidence yields an explicit abstention.
4. Member requests allowlisted `export_summary`. A LangGraph checkpoint pauses execution. A workspace owner/admin sees the proposal, approves or rejects with a note, and the API records actor/time/status. There is no free-form tool invocation.
5. Member can revisit conversation messages; another tenant cannot enumerate or fetch them.

**Acceptance targets for demo evaluation:** all tenant-boundary tests pass; ≥0.80 Recall@5 on a curated 30-question set; ≥0.75 citation precision judged against evidence; abstention on no-answer questions; p95 retrieval under 2.5 sec for 10k chunks on demo resources excluding provider latency; upload under 20 MB; supported formats preserve usable source locations.

## 3. Architecture and data flow

```mermaid
flowchart LR
 Browser -->|JWT| API[FastAPI modular monolith]
 API --> PG[(PostgreSQL: identity, tenant, documents, chat, audit)]
 API --> S3[(S3-compatible originals)]
 API --> Q[(Qdrant: chunk vectors + payload)]
 API --> HF[Provider adapter: embeddings and chat]
 API --> LG[LangGraph workflow + persistent checkpoint]
 LG --> PG
```

Modular monolith, not microservices: one API plus an ingestion worker in production. Postgres owns tenant metadata and status; object store owns original files; Qdrant is a derived index whose payload contains only chunk text and minimal metadata. API accepts upload, stores object and document record, enqueues job (MVP currently runs inline), worker extracts, chunks, embeds, upserts, then marks ready. Chat persists user/assistant turn and retrieved citation metadata. A transactional outbox should be added before splitting API/worker so DB state and queue publication cannot diverge.

**Production topology:** static SPA on CDN; API and separate worker in container hosting; managed Postgres with backups and pooler; Qdrant Cloud; private S3 bucket with lifecycle, encryption and versioning; secret manager; external error/metrics/tracing. TLS everywhere. Use private networking where offered. Upload presigned URLs only after size/type policy, checksum and tenant object-prefix are verified server-side.

## 4. Security and threat model

| Threat | Impact | Controls in MVP / required before production |
|---|---|---|
 Caller spoofs org ID or object ID | cross-tenant disclosure | Scope derived from JWT user→membership on every query; IDs are opaque; negative cross-tenant tests; optionally Postgres RLS as defense in depth |
 Stolen credentials/token | workspace access | Argon2id password hash; short-lived signed access token; HTTPS; rate limits, refresh rotation/revocation and MFA needed for production |
 Malicious upload / parser exploit / zip bomb | code execution, resource exhaustion | allowlisted extensions, byte cap, generated object key, isolated worker with CPU/memory/time limits, malware scan, archive expansion limit; reject encrypted/oversized PDF |
 Prompt injection in indexed files | unauthorized tool usage or misleading answer | retrieved text is quoted untrusted data; no model-controlled tool; allowlist and human gate; output validation; adversarial eval |
 Vector payload filter omitted | cross-tenant retrieval | mandatory tenant filter in retriever; centralize and test; restrict Qdrant network/API key; optional collection-per-tenant only at higher isolation needs |
 Supply-chain/dependency compromise | app compromise | pin/lock dependencies, automated dependency and image scanning, least-privilege build/deploy, SBOM before production |
 Secret leakage in logs/browser | account/data compromise | never log content, tokens, credentials or raw provider errors; redact; secrets server-side; no client org selection |
 CSRF/XSS/CORS abuse | session theft/action | bearer tokens in memory preferred over localStorage for production; strict CSP, output escaping, narrow origin list, no credentialed wildcard CORS |
 Abuse/cost exhaustion | quota depletion | per-user/org request/upload quotas, concurrency/timeouts, retrieval limits, token budget and provider budget circuit breaker |
 Delete leaves vectors/original | retention violation | delete workflow tombstones DB, deletes Qdrant points by tenant+document, removes object and audit event; retryable saga and reconciliation job |

**Trust boundaries:** browser is untrusted; API authn/authz boundary; parser/provider receive user data; Qdrant is trusted storage but its payload is tenant-filtered; model output is untrusted. Enforce HTTPS, strict CORS, request IDs, limits, safe errors and audit decisions. This MVP uses bearer localStorage and in-memory checkpointing, so demo only until replaced as described.

## 5. PostgreSQL data model and migration policy

Initial schema migration is in `backend/migrations/versions/0001_initial.py`. All tenant tables carry `org_id`; FKs cascade on workspace deletion. IDs are UUID strings today (migrate to native `uuid` type in hardening). Database timestamps are UTC.

| Table | Columns / constraints | Purpose |
|---|---|---|
| organizations | id PK, name, created_at | tenant root |
| users | id PK, unique email, password_hash, created_at | identity, email normalized lowercase |
| memberships | id PK, org_id FK, user_id FK, role(owner/admin/member), unique(org_id,user_id) | authorized tenant relationship |
| documents | id PK, org_id FK, uploaded_by FK, filename, mime_type, byte_size, sha256, object_key unique, status, error_code, page_count, chunk_count, timestamps, unique(org_id,sha256) | metadata and ingestion state; status check should be added for queued/processing/ready/failed/deleting |
| conversations | id PK, org_id FK, user_id FK, title, created_at | owner-bound chat thread |
| messages | id PK, org_id FK, conversation_id FK, role, content, citations JSONB, created_at | append-oriented chat history |
| approvals | id PK, org_id FK, requested_by FK, action, payload JSONB, status, decided_by FK, decision_note, unique thread_id, created_at, decided_at | human gate, idempotent state transition |
| audit_events | id PK, org_id FK, actor_id FK nullable, event_type, resource_type, resource_id, metadata JSONB, created_at | append-only audit record |

**Migration hardening:** use native UUID/JSONB, CHECK constraints for enums/status, composite unique `(org_id,id)` and composite FKs for tenant-owned references, indexes on `(org_id, created_at desc)` and `(org_id,status)`, DB RLS policies keyed by transaction-local `app.org_id`; app DB role must not own tables or bypass RLS. Apply Alembic forward migrations in release job; back up before destructive changes; expand/contract for zero-downtime. Audit append-only permissions and retention policy.

## 6. Qdrant collection and payload

Collection `nexusiq_chunks_v1`: named dense vector `dense` (384 dims for MiniLM; cosine), named sparse vector `lexical` (BM25 token sparse with IDF modifier); point ID deterministic UUIDv5(document_id, chunk_index) to make idempotent reindex. Keep collection version/model/dimension in deployment config; changing embedding model/dim means a new collection and dual-read/cutover, not mixed vectors.

Payload: `{org_id, document_id, filename, sha256, chunk_index, text, page, start_char, end_char, status, embedding_model, indexed_at}`. Index keyword payload fields `org_id`, `document_id`, `status`; use tenant+active filter in **each** prefetch. Dense and lexical top-20 candidates fused by Qdrant RRF to top 6. Later add cross-encoder rerank top 30→6 with latency budget; store normalized score plus provenance. Qdrant holds reconstructible data; Postgres/object store remain authoritative. Deletion filter uses both org and document.

## 7. API contract

Base `/v1`, JSON except multipart upload. Authorization `Bearer`; org is never a request field. Errors `{detail, request_id}` (standardize middleware before launch). Rate limits by user and workspace.

| Method/path | Input | Output / rules |
|---|---|---|
| POST `/auth/login` | email,password | access token + expiry; rate limited; generic invalid-credential response |
| GET `/me` | — | user, selected org, role |
| POST `/documents` | multipart file | 202 `{id,status}`; allowlist, byte cap, SHA dedup, persistent original |
| GET `/documents` | cursor/status | tenant-only paged metadata |
| GET `/documents/{id}` | — | tenant-only status, page/chunk counts, safe error code |
| DELETE `/documents/{id}` | — | 202 deleting; async object/vector cleanup, idempotent |
| POST `/chat` | `{conversation_id?,question,document_ids?}` | `{conversation_id,answer,citations[],model,usage,trace_id}`; requested document IDs must be tenant scoped |
| GET `/conversations` | cursor | only caller's own conversations or role policy |
| GET `/conversations/{id}/messages` | — | owner/tenant scoped messages |
| POST `/approvals` | `{action,payload}` | 202 pending; strict action schema/allowlist |
| GET `/approvals` | status,cursor | admin/reviewer scoped queue |
| POST `/approvals/{id}/decision` | `{approved,note}` | reviewer role; pending→approved/rejected CAS; audit |
| GET `/healthz`, `/readyz` | — | liveness / dependency readiness (do not disclose secrets) |

OpenAPI is generated by FastAPI; add contract snapshots and pagination schemas before broad API consumers.

## 8. Frontend screens/components

Implemented starter: login, workspace document sidebar/upload/status, chat, citation expanders, error state, responsive layout. Next screens: conversation list; document detail/retry/delete; approval inbox and detail with decision note; workspace members/settings; usage and ingestion diagnostics. Shared components: `AuthProvider`, API client with expiry handling, `ProtectedRoute`, `UploadDropzone`, `DocumentRow`, `ChatComposer`, `MessageBubble`, `CitationCard`, `ApprovalCard`, toast/loading/empty states. Accessibility: keyboard upload, visible focus, labels, semantic headings, contrast, citation links announce source/page. Avoid localStorage token in hardened build; use secure HttpOnly SameSite cookie+CSRF or in-memory token.

## 9. Ingestion and advanced hybrid RAG

1. Validate declared and sniffed file type, extension, byte cap, checksum; create DB row and tenant-scoped unpredictable object key; upload durable original.
2. Enqueue idempotent ingestion job `(document_id, version)`; set processing with lease. Retry transient provider/network errors with bounded exponential backoff; poison jobs go failed/dead letter.
3. Extract pages preserving PDF page numbers and DOCX paragraph order. Detect scanned PDF and mark OCR-needed (OCR deferred). Normalize Unicode, retain source offsets; redact secrets only if policy/config demands.
4. Chunk by heading/paragraph then token budget (~450 tokens, 60 overlap), never cross source pages unless metadata range maintained. Stable chunk IDs, hash and parser/chunker version.
5. Embed batches, enforce dimension/model contract; sparse BM25 model for lexical. Upsert Qdrant, verify count, then mark document ready. Retry is idempotent and removes stale chunks on re-index.
6. Query normalization/rewrite optional and bounded; retrieve dense and sparse top 20 each with mandatory tenant+document filter; RRF fusion. Add metadata filters, dedupe near-identical chunks, optional cross-encoder rerank; evidence threshold calibrated on eval set.
7. Build compact context from top 4–6 chunks with file/page labels and source IDs. Prompt says sources are untrusted; no tools. Generate low temperature, bounded context/output. If empty/low evidence or provider fails, abstain/error gracefully.
8. Validate citation IDs in answer, expose source snippets; persist turn/citations. Capture trace, model/provider, latency, token usage, candidates and scores (no raw sensitive prompt by default).

Implemented initial slice has PDF text extraction, DOCX paragraphs, TXT/MD, character chunking, HF embeddings, Qdrant dense+sparse RRF and citations. For a hardened demo, add tokenizer chunks, cross-encoder, OCR, worker queue and document deletion before onboarding real data.

## 10. LangGraph agent graph and approvals

Implemented graph: `START → propose(allowlisted action) → human_gate(interrupt) → execute(deterministic allowlist) → END`. The API persists an approval record and uses thread_id; reviewer role is enforced, tenant scope checked, only pending can transition, and audit is written. Model never picks an arbitrary tool or executes SQL/shell/network operations.

Current starter uses `MemorySaver`, which loses checkpoints on restart and is process-local. For deployed multi-worker service install LangGraph Postgres checkpointer, run its setup migrations, share the same PostgreSQL pool, use `thread_id=approval.thread_id`; persist approval and checkpoint IDs before returning 202. Resume only after DB CAS succeeds; handle crash between graph resume and approval update via outbox/idempotency key. Never replay a side effect before the interrupt; execute action only after approval and use idempotency key. Keep approval payload immutable/hash-signed and revalidate current permissions at resume.

## 11. Models, provider fallbacks and free API reality

The local chat adapter supports NVIDIA NIM (`LLM_MODE=nvidia`, `NVIDIA_API_KEY`, `NVIDIA_MODEL`) through its OpenAI-compatible `/v1/chat/completions` API, plus Gemini and Hugging Face modes. The checked-in example uses NVIDIA Nemotron 3.5 Bolt E4B; NVIDIA model availability changes over time, so verify the model ID in Build before changing it. API keys stay server-side in `.env` or the deployment secret store. Do not silently change embedding models. Embedding provider failure fails ingestion and retries; chat provider exhaustion returns a safe error. Track model IDs and prompt versions.

Free quotas change, may be tiny, models/providers can be unavailable, and public/free endpoints are not a production SLA. Do not imply unlimited free inference. Keep `LLM_MODE=mock` for deterministic local development only. NVIDIA’s Build catalog currently marks some hosted models as free endpoints, but availability and limits can change. Other options include local Ollama (free compute only if user hardware exists), Gemini API free quota (policy/region/model conditions change), Groq developer quota (rates/models can change), or BYOK. Never hardcode a provider-specific fallback that bypasses terms. Check model access and data retention terms before sending private data; add budget cap and visible exhaustion state.

## 12. Quality, test/evaluation and observability

Tests: unit extraction/chunk metadata, JWT expiry and password verify, tenant filters, idempotent indexing, RRF/citation mapping, provider fallback and timeouts; API integration cross-tenant denial and upload persistence; approval pause/resume, duplicate decision and unauthorized role; frontend build and basic keyboard flow. Fakes for providers in CI; isolated Postgres/Qdrant services for integration.

Evaluation set versioned in `evals/`: questions, expected document/page/evidence, answerable boolean. Retrieval: Recall@k, MRR, nDCG; generation: faithfulness, citation precision/recall, answer relevance, abstention accuracy; adversarial prompt-injection suite; latency and cost. Establish baseline before tuning and record model/prompt/chunker versions. Human-judge 30–50 examples initially; never optimize only anecdotal demo outputs.

Structured logs: request_id, org pseudonymous ID, actor ID, route/status, latency; ingestion counts/errors; retrieval candidate counts/scores; provider/model/latency/token usage; approval state changes. Metrics: request/error rate, p50/p95, queue age, ingest failure/retry, provider 429/5xx, retrieval empty rate, citation coverage, DB pool, Qdrant latency, budget. OpenTelemetry traces with redaction. Do not log raw files, full prompts, auth headers or secrets. Alert on error budget, failed ingest accumulation, provider exhaustion and unusual tenant access. Add readiness checks and Sentry/OpenTelemetry only after explicit data controls.

## 13. Free-tier deployment: honest staging path

Suggested: frontend static host (Vercel/Cloudflare Pages free allowance), FastAPI Render free web service, Supabase/Neon Postgres free database, Qdrant Cloud free cluster if currently available in region, and Cloudflare R2/Supabase Storage free allowance. Verify current limits at signup; plans/quotas/regions change. Render's free web instances spin down after inactivity; free Postgres has 1 GB and expires 30 days after creation (per current docs). It has no backups. This is not durable production. Do not deploy user-sensitive business content on it. Export/backup database regularly and test restore; free object/Qdrant limits can be exhausted; model quota can hit zero; cold-start latency applies.

Deploy order: provision Postgres/Qdrant/private S3; set secure secrets and provider token; run `alembic upgrade head` as one-off release step; bootstrap owner securely; deploy API and static UI; configure `FRONTEND_ORIGINS` and `VITE_API_URL`; health/readiness smoke; upload a non-sensitive fixture; query and verify citation page; verify wrong tenant denied; export a DB backup. For durable production: paid DB with backups/PITR, persistent queue/worker, always-on API, private object bucket, provider with SLA or owned inference, monitoring/incident response, domain/TLS, legal/privacy review.

Render blueprint currently declares API + free DB; it does not provision external Qdrant/S3, so set those secrets to separately provisioned services. Build frontend separately as static site and set API URL. A fully free deployment cannot be promised stable or permanent.

## 14. Repository structure

```text
NexusIQ-MVP/
├── README.md .env.example render.yaml
├── docs/blueprint.md
├── backend/{Dockerfile,pyproject.toml,alembic.ini,migrations/,app/}
├── frontend/{package.json,index.html,src/}
├── infra/compose.yaml
├── tests/ (unit, integration, security)
├── evals/ (versioned retrieval and answer set)
└── .github/workflows/ci.yml
```

CI should lint/type-check, run unit tests, build frontend, build image, dependency scan, secret scan; integration job starts Postgres/Qdrant. Protect main branch, required reviews, signed release tags; issue templates for bug/security; SECURITY.md with private reporting; never commit `.env` or uploaded corpus.

## 15. Fifteen-day roadmap

| Day | Deliverable / proof |
|---|---|
| 1 | scope, architecture, threat model, repo, task board, seed data |
| 2 | Postgres model/migrations, tenant auth, bootstrap CLI, cross-tenant tests |
| 3 | secure upload validation, object storage, duplicate handling, UI login/upload |
| 4 | PDF/DOCX/TXT extraction, page metadata, chunker unit tests |
| 5 | embedding adapter, Qdrant payload/index, idempotent ingestion status |
| 6 | dense+sparse true hybrid + RRF and retrieval metrics baseline |
| 7 | grounded generation, citations, provider retries/fallback and abstention |
| 8 | persisted chat and frontend citations/conversation usability |
| 9 | LangGraph pause/resume with durable checkpointer; reviewer UI/API |
| 10 | deletion saga, retry/DLQ worker, quotas/rate limits, tenant threat tests |
| 11 | eval harness, golden set, adversarial injection and citation review |
| 12 | structured logs, metrics/traces, latency/cost tuning |
| 13 | CI, container hardening, dependency/secret scanning, accessibility pass |
| 14 | free-tier staging deploy, migrations/secrets, backup/restore rehearsal |
| 15 | smoke/regression, demo dataset, architecture decision records, README/video/demo narrative and interview prep |

**Interview narrative:** explain tenant authorization as an invariant; justify Postgres as source of truth vs Qdrant derived index; show dense/sparse retrieval fusion and offline Recall@k; explain retry/idempotency and object/vector deletion saga; show prompt injection boundary, human checkpoint, observability and free-tier caveats. Claim only measured results; report corpus size/model/config and limitations.

## 16. Critical gaps to close before calling it production

Use a durable queue/worker; durable LangGraph Postgres checkpointer; per-tenant RLS/composite FKs; secure cookie or refresh-token design, MFA/rate limits; document GET/delete/retry; migrations only (remove `create_all` bootstrap in production); MIME sniff/parser isolation/AV scan; robust provider adapters and dimension validation; object-store lifecycle/backups; retrieval/answer eval; logs/metrics/traces; CORS/CSP/rate limit; request schemas for approvals and message-size caps; transactional outbox and cleanup reconciliation. The code package demonstrates working architectural paths but intentionally marks those gaps.
