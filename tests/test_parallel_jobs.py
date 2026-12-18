import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.db.database import Base
from src.db.jobs import Jobs


@pytest.mark.skipif(not os.getenv("CI_POSTGRES_URL"), reason="CI database required")
def test_parallel_workers():
    engine = create_engine(os.environ["CI_POSTGRES_URL"])
    Base.metadata.create_all(engine)
    jobs = Jobs(sessionmaker(engine))
    payload = dict(email_from="a@example.com", email_to="b@example.com",
                   email_subject="Help", email_body="Question")
    delivery = str(uuid4())

    class Graph:
        def invoke(self, state):
            return {"generated_response": "Thanks"}

    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = set(pool.map(lambda _: jobs.submit(payload, delivery), range(12)))
        assert len(ids) == 1
        ids.update(jobs.submit(payload) for _ in range(23))
        results = list(pool.map(lambda _: jobs.run_one(Graph()), range(32)))
    assert sum(results) == 24
    assert all(jobs.read(key)["status"] == "completed" for key in ids)
    engine.dispose()


@pytest.mark.skipif(not os.getenv("CI_BROKER"), reason="CI services required")
def test_broker(monkeypatch):
    from src.ops import hint, notify
    monkeypatch.setenv("REDIS_URL", "redis://localhost")
    monkeypatch.setenv("AMQP_URL", "amqp://guest:guest@localhost:5672/%2F")
    key = str(uuid4())
    notify(key)
    notify(key)
    assert hint() == key
    assert hint() is None
