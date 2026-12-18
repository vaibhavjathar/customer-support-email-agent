"""Synthetic SQLite job overhead only. Uses its own temporary database."""
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.db.database import Base
from src.db.jobs import Jobs


class Stub:
    def invoke(self, state):
        return {"generated_response": "Synthetic draft"}


def main():
    with TemporaryDirectory() as folder:
        engine = create_engine("sqlite:///" + str(Path(folder) / "bench.db"))
        Base.metadata.create_all(engine)
        jobs = Jobs(sessionmaker(engine))
        durations = []
        for _ in range(100):
            start = perf_counter()
            key = jobs.submit(dict(email_from="example@example.com", email_to="help@example.com",
                                   email_subject="Benchmark", email_body="Synthetic"))
            if not jobs.run_one(Stub(), key):
                raise RuntimeError("Job was not claimed")
            durations.append(perf_counter() - start)
        if jobs.counts() != {"completed": 100}:
            raise RuntimeError("Missing results")
        print(f"SQLite, 100 synthetic jobs, no model. "
              f"p95 {sorted(durations)[94] * 1000:.2f} ms, "
              f"{100 / sum(durations):.1f} jobs/s")
        engine.dispose()


if __name__ == "__main__":
    main()
