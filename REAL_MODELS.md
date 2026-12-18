# Live inference

Use Python 3.12. For the Mac setup install requirements-api.txt in the email virtual environment and mlx-lm in a separate Apple Silicon environment. Start model_server.py with the latter. It loads mlx-community/Qwen2.5-1.5B-Instruct-4bit, downloads weights once if necessary and binds only to 127.0.0.1:8090. MLX_MODEL_DIR can point at an existing copy of this model.

In two more terminals run `.venv/bin/python demo.py live` and `.venv/bin/python demo.py frontend`. Open http://127.0.0.1:5173. The live API calls the model for routing, sentiment, retrieval, drafting and a separate evidence evaluation. Exact financial and login terms can override classification. Refund replies use a model greeting and the billing policy verbatim. Model errors require review. No messages are sent. The API documents request headers at /docs. This local-only setup has public demo access tokens and must never be exposed externally.

To use Groq instead, add the following variables to email/.env and restart the live API. A real key is needed only for cloud requests. Never commit the file. Request content and evidence go to Groq in this mode.

    AI_PROVIDER=groq
    GROQ_API_KEY=replace_me
    GROQ_MODEL=qwen/qwen3.8-27b

Choose a model enabled for your account. COMPLEX_MODEL and EVALUATOR_MODEL override the hosted model for difficult drafts and assessment. Switch back with AI_PROVIDER=mlx. Keep the local model server running for drone notes.

WORKSPACE selects an isolated local SQLite directory for one process. Keep each workspace's API and live-worker configuration identical. This is a development profile, not a shared authenticated tenancy service. Approved history requires the Previous-Job header and retains up to three matching approved drafts. Use only synthetic inputs in this local profile. The separate production deployment guidance is in RUNBOOK.md. The simulation launcher remains available for CI.

### Offline policy checks

The reviewer compares whole quantities, including currency amounts, percentages, time ranges and business-day qualifiers. Unsupported figures are flagged even when they are substrings of documented values. This lexical check cannot establish that a number applies to the right policy. Review the underlying evidence before approval.
