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
