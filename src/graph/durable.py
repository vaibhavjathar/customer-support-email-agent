"""Checkpoints belong to the workspace database, keyed by job id."""
import os
from contextlib import contextmanager
from src.graph.workflow import build_email_support_graph


@contextmanager
def session():
    url = os.environ["CHECKPOINT_URL"]
    if url.startswith("postgresql://"):
        from langgraph.checkpoint.postgres import PostgresSaver
        factory = PostgresSaver
    else:
        from langgraph.checkpoint.sqlite import SqliteSaver
        factory = SqliteSaver
    with factory.from_conn_string(url) as saver:
        saver.setup()
        yield build_email_support_graph(saver)


def execute(graph, key, payload):
    if not os.getenv("CHECKPOINT_URL"):
        return graph.invoke(payload)
    config = {"configurable": {"thread_id": key}}
    with session() as flow:
        snap = flow.get_state(config)
        if snap.values and (not snap.next or "human_review" in snap.next):
            return snap.values
        return flow.invoke(None if snap.values else payload, config, durability="sync")


def resume(key, draft):
    if not os.getenv("CHECKPOINT_URL"):
        return
    config = {"configurable": {"thread_id": key}}
    with session() as flow:
        snap = flow.get_state(config)
        if not snap.values:
            raise ValueError("Missing checkpoint")
        if not snap.next:
            if snap.values.get("generated_response") == draft:
                return
            raise ValueError("Completed checkpoint does not match the decision")
        flow.update_state(config, {"generated_response": draft, "requires_human_review": False},
                          as_node="human_review")
        flow.invoke(None, config, durability="sync")
