# Email review release

## Local simulation

Use Python 3.12 and requirements-api.txt. Start these in two terminals at the repository root.

```sh
.venv/bin/python demo.py backend
.venv/bin/python demo.py frontend
```

Open http://127.0.0.1:5173 and choose Refund. Edit a response and approve, then process another request and reject it. The browser uses the synchronous endpoint. For POST /api/v1/jobs also run `.venv/bin/python demo.py worker`. Demo data persists in .demo. Only use synthetic data. Demo keys are public constants for loopback testing. Production does not serve this interface.

## Workspace isolation and scale

Deploy deploy/workspace.yaml in a dedicated namespace per organization. Replace the image with your build of Dockerfile.orchestrator. Provide separate support-api-config and support-worker-config secrets. Each organization needs isolated PostgreSQL databases, keys, queues, Redis storage, telemetry and provider accounts. Never share an instance between organizations. No self-service tenant provisioning or user roles are implemented.

Initialize metadata and checkpoint tables with one instance before scaling. PostgreSQL DATABASE_URL uses the postgresql+psycopg scheme. Set CHECKPOINT_URL to a postgresql:// connection for the checkpoint database. Each organization needs its own URL. A file path is supported only for single-host development. Approval resumes at finalization, while rejection ends the job without delivery. Rejected checkpoints retain the pre-review draft. Include checkpoint data in retention and deletion procedures. The checkpoint store and job store do not share a transaction.

Optional AMQP_URL and REDIS_URL provide RabbitMQ notifications and 60-second duplicate hint suppression. SQL remains authoritative. Workers poll SQL when notifications are missing. HPA requires resource metrics. Validate network policies, TLS, database backups, resource limits and costs in staging before rollout.

## Operator controls

- PUT /api/v1/preferences/{customer} with a style of brief, detailed, formal or friendly. Only trusted intake clients may assign customer IDs.
- POST /api/v1/providers/{provider}/{id} with API and reviewer headers. Gmail and Outlook import a single message. HubSpot returns contact fields and Zendesk returns ticket metadata. Configure GMAIL_ACCESS_TOKEN, OUTLOOK_ACCESS_TOKEN, HUBSPOT_ACCESS_TOKEN or ZENDESK_ACCESS_TOKEN and ZENDESK_SUBDOMAIN in the runtime, never in source control. These read-only adapters expect externally provisioned tokens. OAuth enrollment, refresh and mailbox subscription are external.
- Run python -m src.integrations under an operator-controlled MCP client to expose the contact and ticket tools over stdio. Do not expose them to untrusted email text.
- Set COMPLEX_MODEL for long, urgent and refund drafts. The category nodes choose policies for a shared model. A deterministic reviewer flags some unsupported claims. It cannot detect all hallucinations.
- Configure OTEL_EXPORTER_OTLP_ENDPOINT for an OTLP HTTP collector. MODEL_USD_PER_MILLION accepts a JSON object mapping model IDs to [input,output] rates. Missing prices omit the estimate. Verify provider usage fields. The cooldown is process-local. A Langfuse server is not provisioned.

## Verification

The Orchestrator workflow runs targeted job, API, integration and concurrency tests plus a real browser flow and Docker startup test. External services use test doubles except PostgreSQL, Redis and RabbitMQ. No production credentials, real mail or model calls are used. Kubernetes configuration is a deployment template and requires cluster validation.
