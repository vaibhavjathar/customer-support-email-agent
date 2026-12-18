from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.api import routes
from src.db.database import Base
from src.db.jobs import Jobs
from src.services.knowledge_service import KnowledgeService
from src.services.llm_service import LLMService
from src.nodes import knowledge_retriever

MAIL = dict(email_from="a@example.com", email_to="b@example.com",
            email_subject="Payment", email_body="Refund?")


@pytest.fixture
def client(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/test.db")
    Base.metadata.create_all(engine)
    monkeypatch.setattr(routes, "jobs", Jobs(sessionmaker(engine)))
    monkeypatch.setenv("REVIEW_TOKEN", "test-only")
    monkeypatch.setattr(LLMService, "__init__", lambda self: None)
    for name, answer in {
        "classify_email": "billing", "analyze_sentiment": {},
        "retrieve_knowledge_queries": ["refund", "refund"],
        "generate_response": "Draft", "assess_priority": {"priority_level": "low"},
    }.items():
        monkeypatch.setattr(LLMService, name, Mock(return_value=answer))
    index = KnowledgeService.__new__(KnowledgeService)
    index.use_faiss = False
    index.documents = [dict(id="42", title="Refund", content="Within 14 days", category="billing")]
    monkeypatch.setattr(knowledge_retriever, "knowledge_index", lambda: index)
    app = FastAPI()
    app.include_router(routes.router)
    with TestClient(app) as session:
        yield session
    engine.dispose()


def test_grounding_and_replay(client):
    headers = {"Idempotency-Key": "one"}
    url = "/api/v1/process-email"
    response = client.post(url, json=MAIL, headers=headers)
    assert response.status_code == 200
    assert response.json()["source_ids"] == ["42"]
    assert "Within 14 days" in LLMService.generate_response.call_args.kwargs["knowledge_context"]
    assert "finalize" in response.json()["processing_steps"]
    assert client.post(url, json=MAIL, headers=headers).json() == response.json()
    LLMService.generate_response.assert_called_once()
    assert client.post(url, json=dict(MAIL, email_body="other"), headers=headers).status_code == 409


def test_no_evidence_requires_approval(client):
    LLMService.retrieve_knowledge_queries.return_value = []
    job = client.post("/api/v1/jobs", json=MAIL)
    assert job.status_code == 202
    url = "/api/v1/jobs/" + job.json()["id"]
    assert routes.jobs.run_one(routes.support_graph)
    item = client.get(url).json()
    assert item["status"] == "review"
    assert "finalize" not in item["result"]["processing_steps"]
    body = {"decision": "approve", "edited_response": "Reviewed"}
    assert client.post(url + "/review", json=body).status_code == 403
    headers = {"X-Review-Token": "test-only"}
    approved = client.post(url + "/review", json=body, headers=headers)
    assert approved.json()["result"]["generated_response"] == "Reviewed"
    assert client.post(url + "/review", json=body, headers=headers).status_code == 409


def test_access_and_counts(client, monkeypatch):
    monkeypatch.setenv("ORCHESTRATOR_API_KEY", "sample")
    assert client.post("/api/v1/jobs", json=MAIL).status_code == 401
    client.headers.update({"X-API-Key": "sample"})
    assert client.post("/api/v1/jobs", json=MAIL).status_code == 202
    assert client.get("/api/v1/ops/queue").status_code == 403
    assert client.get("/api/v1/ops/queue", headers={"X-Review-Token": "test-only"}).json() == {"queued": 1}


def test_import_and_history(client, monkeypatch):
    monkeypatch.setenv("ORCHESTRATOR_API_KEY", "sample")
    client.headers.update({"X-API-Key": "sample"})
    raw = b"From: a@example.com\r\nTo: b@example.com\r\nSubject: Help\r\n\r\nRefund?"
    headers = {"Content-Type": "message/rfc822", "Idempotency-Key": "delivery"}
    item = client.post("/api/v1/imports/eml", content=raw, headers=headers)
    assert item.status_code == 202
    key = item.json()["id"]
    assert client.post("/api/v1/imports/eml", content=raw, headers=headers).json()["id"] == key
    LLMService.assess_priority.return_value = {"priority_level": "high"}
    assert routes.jobs.run_one(routes.support_graph)
    client.headers.update({"Previous-Job": key})
    url = "/api/v1/process-email"
    assert client.post(url, json=MAIL).status_code == 422
    assert routes.jobs.decide(key, "approve", "Previous answer")
    assert client.post(url, json=dict(MAIL, email_from="x@example.com")).status_code == 422
    assert client.post(url, json=MAIL).status_code == 200
    assert "Previous answer" in LLMService.generate_response.call_args.kwargs["body"]


def test_hybrid_consensus():
    index = KnowledgeService.__new__(KnowledgeService)
    index.use_faiss = True
    index.index = object()
    first, common, last = ({"id": n} for n in range(3))
    index._keyword_search = Mock(return_value=[first, common])
    index.search_knowledge_base = Mock(return_value=[last, common])
    assert index.hybrid_search(["payment", "payment"], "billing", limit=1) == [common]
    index.search_knowledge_base.assert_called_once()


def test_checkpoint_resume(client, monkeypatch, tmp_path):
    from src.graph.durable import session
    monkeypatch.setenv("CHECKPOINT_URL", str(tmp_path / "checkpoints.db"))
    LLMService.retrieve_knowledge_queries.return_value = []
    key = client.post("/api/v1/jobs", json=MAIL).json()["id"]
    assert routes.jobs.run_one(routes.support_graph)
    config = {"configurable": {"thread_id": key}}
    with session() as flow:
        assert flow.get_state(config).next == ("human_review",)
    assert routes.jobs.decide(key, "approve", "Checked")
    with session() as flow:
        snap = flow.get_state(config)
        assert not snap.next and snap.values["generated_response"] == "Checked"
        assert "finalize" in snap.values["processing_steps"]
    LLMService.generate_response.assert_called_once()


@pytest.mark.parametrize("answer,reason", [
    ("Refund approved", "unverified_action"), ("Wait 99 days", "unsupported_amount_or_deadline"),
    ("We credited $123", "unverified_action"), ("Within 14 days", None),
])
def test_draft_policy(client, answer, reason, monkeypatch):
    monkeypatch.setenv("COMPLEX_MODEL", "test-large")
    LLMService.classify_email.return_value = "refund"
    LLMService.generate_response.return_value = answer
    result = client.post("/api/v1/process-email", json=MAIL).json()
    assert result["specialist"] == "refund"
    assert result["selected_model"] == "test-large"
    if reason:
        assert result["requires_human_review"] and reason in result["review_reasons"]
    else:
        assert not result["review_reasons"]


@pytest.mark.parametrize("provider", ["gmail", "outlook", "hubspot", "zendesk"])
def test_read_tools(client, monkeypatch, provider):
    import base64
    import httpx
    from src import integrations
    monkeypatch.setenv("ORCHESTRATOR_API_KEY", "sample")
    monkeypatch.setenv(provider.upper() + "_ACCESS_TOKEN", "fixture")
    monkeypatch.setenv("ZENDESK_SUBDOMAIN", "example")
    raw = b"From: a@example.org\r\nTo: b@example.org\r\nSubject: Billing\r\n\r\nInvoice"
    def respond(request):
        assert request.headers["Authorization"] == "Bearer fixture"
        assert request.method == "GET"
        if provider == "outlook":
            return httpx.Response(200, content=raw)
        return httpx.Response(200, json={"raw": base64.urlsafe_b64encode(raw).decode(),
                                       "properties": {"firstname": "Alex"}, "ticket": {"status": "open"}})
    lookup = integrations.lookup
    with httpx.Client(transport=httpx.MockTransport(respond)) as transport:
        monkeypatch.setattr(integrations, "lookup", lambda name, key: lookup(name, key, transport))
        client.headers.update({"X-API-Key": "sample", "X-Review-Token": "test-only"})
        url = f"/api/v1/providers/{provider}/123"
        result = client.post(url)
        assert result.status_code == 200
        field = {"hubspot": "firstname", "zendesk": "status"}.get(provider, "id")
        assert result.json()[field]
        assert client.post(url).json() == result.json()


def test_style(client):
    url = "/api/v1/preferences/customer1"
    assert client.put(url, json={"style": "brief"}).status_code == 403
    client.headers.update({"X-Review-Token": "test-only"})
    assert client.put(url, json={"style": "brief"}).status_code == 200
    assert client.get(url).json()["style"] == "brief"
    assert client.put(url, json={"style": "injected instructions"}).status_code == 422


def test_provider_breaker(monkeypatch):
    from src import ops
    monkeypatch.setattr(ops, "until", 0)
    monkeypatch.setattr(ops, "failures", 0)
    monkeypatch.setattr(ops, "monotonic", lambda: 100)
    for _ in range(5):
        ops.callbacks()[0].on_llm_error(RuntimeError())
    with pytest.raises(RuntimeError):
        ops.callbacks()
    monkeypatch.setattr(ops, "monotonic", lambda: 131)
    assert ops.callbacks()


def test_trace_price(monkeypatch):
    from src import ops
    from contextlib import nullcontext
    from types import SimpleNamespace
    span = Mock()
    monkeypatch.setattr(ops.tracer, "start_as_current_span", lambda *a, **kw: nullcontext(span))
    monkeypatch.setenv("MODEL_USD_PER_MILLION", '{"stub":[1,2]}')
    msg = SimpleNamespace(response_metadata={"model_name": "stub"},
                          usage_metadata={"input_tokens": 10, "output_tokens": 20})
    ops.Usage().on_llm_end(SimpleNamespace(generations=[[SimpleNamespace(message=msg)]]))
    span.set_attribute.assert_any_call("estimated_usd", 0.00005)


def test_login_routes_to_account_articles(client):
    index = knowledge_retriever.knowledge_index()
    index.documents = [dict(id="acc", category="account", title="Password Reset", content="Steps")]
    LLMService.classify_email.return_value = "technical"
    response = client.post("/api/v1/process-email", json=dict(MAIL, email_body="Reset my password"))
    assert response.json()["source_ids"] == ["acc"]


def test_offline_typo_search():
    index = KnowledgeService.__new__(KnowledgeService)
    index.documents = [dict(id="1", title="Password reset", category="account", content="Reset here")]
    index.use_faiss = False
    assert index.hybrid_search(["passwrod"], "account")[0]["id"] == "1"
    assert not index.hybrid_search(["passwrod"], "billing")


def test_faiss_encoder_initialization(tmp_path, monkeypatch):
    import json
    import sys
    from src.services import knowledge_service as module
    folder = tmp_path / "data" / "faiss_index"
    folder.mkdir(parents=True)
    (folder / "index.faiss").touch()
    (folder / "metadata.json").write_text(json.dumps({
        "documents": [{"id": "one"}], "doc_ids": ["one"], "embedding_model": "all-MiniLM-L6-v2"}))
    fake = Mock()
    fake.read_index.return_value.ntotal = 1
    encoder = Mock()
    monkeypatch.setitem(sys.modules, "faiss", fake)
    monkeypatch.setattr(module, "__file__", str(tmp_path / "src" / "services" / "service.py"))
    monkeypatch.setattr(module, "HAS_FAISS", True)
    monkeypatch.setattr(module, "HuggingFaceEmbeddings", encoder, raising=False)
    service = KnowledgeService()
    assert service.use_faiss and service.embeddings is encoder.return_value
    encoder.assert_called_once_with(model_name="all-MiniLM-L6-v2", model_kwargs={"device": "cpu"})


def test_live_evaluation_rejects_missing_provider(monkeypatch):
    from src.graph.experts import evaluate
    from src.services import inference
    monkeypatch.setenv("AI_PROVIDER", "mlx")
    monkeypatch.setattr(inference, "complete", Mock(side_effect=TimeoutError()))
    result = evaluate(dict(email_body="Hi", generated_response="We will process the refund",
                           knowledge_context="Refunds require review"))
    assert result["assessment"] == "unavailable"
    assert "unsupported_commitment" in result["review_reasons"]


def test_policy_constrained_refund(monkeypatch):
    from src.services import inference
    monkeypatch.setattr(inference, "complete", Mock(return_value="We will refund you!"))
    model = inference.LiveModel()
    model.specialist, model.preferences, model.draft_model = "refund", "", "test"
    draft = model.generate_response("Test", "Refund", "refund",
                                   "[bill_003] Policy\n  Approval required.\n")
    assert draft == "Approval required."


def test_local_never_sends_cloud_key(monkeypatch):
    from src.services import inference
    monkeypatch.setenv("AI_PROVIDER", "mlx")
    result = Mock()
    result.json.return_value = {"choices":[{"message":{"content":"billing"}}]}
    request = Mock(return_value=result)
    monkeypatch.setattr(inference.httpx, "post", request)
    assert inference.LiveModel().classify_email("Login error", "Forgot password") == "account"
    assert request.call_args.args[0].startswith("http://127.0.0.1:")
    assert not request.call_args.kwargs["headers"]
