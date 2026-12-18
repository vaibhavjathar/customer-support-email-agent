"""Run with python -m src.worker alongside the API."""
import logging
import os
import time
from src.ops import hint

from src.db.database import Base, engine
from src.db.jobs import Jobs
from src.graph import build_email_support_graph


def main():
    if os.getenv("ENVIRONMENT") == "production" and not os.getenv("DATABASE_URL"):
        raise RuntimeError("Set a shared DATABASE_URL for production workers")
    Base.metadata.create_all(engine)
    jobs = Jobs()
    graph = build_email_support_graph()
    while True:
        try:
            if jobs.run_one(graph, hint()):
                continue
        except Exception as exc:
            logging.error("Job processing error: %s", type(exc).__name__)
        time.sleep(1)


if __name__ == "__main__":
    main()
