"""Loopback-only development servers. Never use these fixed demo keys in production."""
import os
import sys
from pathlib import Path


def main():
    os.chdir(Path(__file__).resolve().parent)
    if sys.argv[1:] == ["frontend"]:
        from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
        from functools import partial
        print("Inbox: http://127.0.0.1:5173", flush=True)
        ThreadingHTTPServer(("127.0.0.1", 5173), partial(SimpleHTTPRequestHandler, directory="frontend")).serve_forever()
        return
    if sys.argv[1:] in (["live"], ["live-worker"]):
        from dotenv import load_dotenv
        load_dotenv(Path(".env"))
        provider = os.getenv("AI_PROVIDER", "mlx")
        if provider not in ("mlx", "groq"):
            raise SystemExit("AI_PROVIDER must be mlx or groq")
        if provider == "groq" and not os.getenv("GROQ_API_KEY"):
            raise SystemExit("Set GROQ_API_KEY in email/.env")
        if provider == "mlx":
            os.environ.update(GROQ_API_KEY="local", GROQ_MODEL="mlx-community/Qwen2.5-1.5B-Instruct-4bit")
            os.environ.pop("COMPLEX_MODEL", None)
        import re
        name = os.getenv("WORKSPACE", "personal")
        if not re.fullmatch("[a-zA-Z0-9_-]{1,40}", name):
            raise SystemExit("Invalid workspace name")
        folder = Path(".demo") / provider / name
        folder.mkdir(parents=True, exist_ok=True)
        os.environ.update(ENVIRONMENT="development", DEMO_MODE="0", AI_PROVIDER=provider,
                          DATABASE_URL="sqlite:///" + str(folder / "jobs.db"),
                          CHECKPOINT_URL=str(folder / "steps.db"),
                          REVIEW_TOKEN="demo-review", ORCHESTRATOR_API_KEY="demo-access")
        for key in ("GMAIL_ACCESS_TOKEN", "OUTLOOK_ACCESS_TOKEN", "HUBSPOT_ACCESS_TOKEN", "ZENDESK_ACCESS_TOKEN"):
            os.environ.pop(key, None)
        if sys.argv[1] == "live-worker":
            from src.worker import main as work
            work()
        else:
            import uvicorn
            uvicorn.run("src.api.main:app", host="127.0.0.1", port=8000)
        return
    if sys.argv[1:] not in (["backend"], ["worker"]):
        raise SystemExit("Use python demo.py backend | worker | frontend")
    Path(".demo").mkdir(exist_ok=True)
    for key in ("REDIS_URL", "AMQP_URL", "OTEL_EXPORTER_OTLP_ENDPOINT", "COMPLEX_MODEL"):
        os.environ.pop(key, None)
    os.environ.update(ENVIRONMENT="development", DEMO_MODE="1", GROQ_API_KEY="offline",
                      DATABASE_URL="sqlite:///.demo/inbox.db", CHECKPOINT_URL=".demo/steps.db",
                      REVIEW_TOKEN="demo-review", ORCHESTRATOR_API_KEY="demo-access")
    if sys.argv[1] == "worker":
        from src.worker import main as work
        work()
    else:
        import uvicorn
        uvicorn.run("src.api.main:app", host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
