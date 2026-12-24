# Operating the Enterprise AI Support Orchestrator

This is a single-organization draft service. It never delivers messages. Give the API key only to trusted backend clients. Each client with this key can read all stored emails. A reviewer also needs a separate token. Keep it out of browser bundles.

## Start the API and worker

Build with `docker build -f Dockerfile.orchestrator -t support-api .`. Inject these variables through the runtime environment. Keep real values out of Git and image layers.

| Variable | Purpose |
| --- | --- |
| GROQ_API_KEY | Provider access. Processing sends email content and selected context to Groq. |
| GROQ_MODEL | Optional model override |
| DATABASE_URL | Use postgresql+psycopg://user:password@host/db for a shared database. SQLite defaults to ./data/agent.db for development. |
| ORCHESTRATOR_API_KEY | Required for production API startup. Set X-API-Key on every /api/v1 request. |
| REVIEW_TOKEN | Required for decisions and queue counts. Set X-Review-Token on these requests. |

Start the API first against an empty or backed-up database. Startup creates missing tables, including email_jobs. It does not migrate existing columns. After /health responds, start workers with the same database and model configuration. Separate containers with the default SQLite setting have separate queues.

```sh
docker run -d --name support-api -p 127.0.0.1:8000:8000 \
  -e GROQ_API_KEY -e DATABASE_URL -e ORCHESTRATOR_API_KEY -e REVIEW_TOKEN support-api
docker run -d --name support-worker -e GROQ_API_KEY -e DATABASE_URL support-api python -m src.worker
```

The lean image fuses keyword and character-trigram search. With optional FAISS dependencies, embeddings and a compatible prebuilt index, the service combines rankings by article ID. Restart workers after changing the index. Source IDs identify retrieved excerpts. They do not verify every claim.

## Process a request

```sh
curl -fsS http://127.0.0.1:8000/api/v1/jobs \
  -H "X-API-Key: $ORCHESTRATOR_API_KEY" -H 'Idempotency-Key: mailbox1-event123' \
  -H 'Content-Type: application/json' \
  -d '{"email_from":"customer@example.org","email_to":"support@example.org","email_subject":"Invoice","email_body":"Where is my invoice?"}'
```

1. Save the returned id. Poll GET /api/v1/jobs/{id} with backoff. A repeated key and identical payload reuse the job. Changed content returns 409. Namespace keys by mailbox and use an opaque delivery ID.
2. The worker classifies and analyzes sentiment concurrently. Retrieval uses classification. Generation waits for both branches. Missing evidence, errors and escalations require review.
3. For review, POST /api/v1/jobs/{id}/review with both access headers and JSON `{"decision":"approve","edited_response":"Reviewed text"}` or `{"decision":"reject"}`. Only one decision wins. Rejection clears the draft. Completed means ready for inspection. No mail is sent.
4. For a follow-up, optionally set Previous-Job on a JSON submission. Only a human-approved draft with matching sender, recipient and customer ID qualifies. Up to 1,500 characters become context. Trusted clients must check thread ownership before supplying this header.
5. A trusted adapter can POST a raw message/rfc822 body to /api/v1/imports/eml with an Idempotency-Key. The limit is 512 KiB. Only the first plain text body is used. Validate sender identity upstream. HTML-only mail and attachments are unsupported.

POST /api/v1/process-email retains synchronous draft generation. A job already claimed by a worker may return 409 with its state. Poll the job ID. A processing exception returns 503 with the ID. Prefer /jobs when workers are active.

## Recovery and monitoring

GET /api/v1/ops/queue returns counts by state. Watch for growing queued, review and failed counts. A worker leases a job for 600 seconds. Expired leases allow another worker to retry the entire graph. The old worker cannot overwrite the newer result. Model calls can repeat. Uncaught graph failures retry after 2 and 4 seconds, up to three attempts. Handled node failures route to review. Investigate failed jobs before intentional resubmission with a fresh key. No automatic deletion is configured.

Use TLS, rate limits, request size limits and isolated database credentials before accepting real mail. Set a retention policy for both tables, backups and logs. Development mode allows unauthenticated access when the API key is absent. Keep it private. The service has no per-user permissions, provider OAuth sync or automatic delivery.

## Verification

GitHub Actions runs offline model doubles, SQLite recovery tests, a PostgreSQL concurrent worker test and an API container smoke test. The benchmark command `python -m src.queue_benchmark` measures 100 sequential SQLite jobs in a temporary database with a stub graph. Actual capacity depends on model latency, provider quotas and workload. Before rollout, evaluate draft quality with a consented test set and measure end-to-end latency, escalation rate and model cost in staging.
