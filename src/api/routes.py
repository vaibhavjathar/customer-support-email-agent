"""Email processing and durable job status."""
import logging
from email import policy
from email.parser import BytesParser
import os
import secrets
from typing import Literal

from pydantic import BaseModel, Field

from fastapi import Body, APIRouter, Depends, Header, HTTPException, Query

from src.db.jobs import Jobs, KeyConflict
from src.graph import build_email_support_graph
from src.ops import notify
from src.schemas.email import EmailRequest, EmailResponse
from src.services.db_service import DBService

logger = logging.getLogger(__name__)


def require_access(x_api_key: str = Header("")):
    expected = os.getenv("ORCHESTRATOR_API_KEY")
    if expected and not secrets.compare_digest(expected.encode(), x_api_key.encode()):
        raise HTTPException(401, "API access required")


router = APIRouter(prefix="/api/v1", tags=["emails"], dependencies=[Depends(require_access)])
jobs = Jobs()
support_graph = build_email_support_graph()


def database():
    service = DBService()
    try:
        yield service
    finally:
        service.close()


def require_integration():
    if not os.getenv("ORCHESTRATOR_API_KEY"):
        raise HTTPException(403, "Configure authenticated intake first")


def enqueue(request: EmailRequest, previous_job: str | None = Header(None, max_length=64),
            idempotency_key: str | None = Header(
        None, min_length=1, max_length=256)):
    payload = request.model_dump()
    if previous_job:
        require_integration()
        previous = jobs.approved_context(previous_job, payload)
        if not previous:
            raise HTTPException(422, "No matching approved history")
        payload["previous_draft"] = previous
        payload["parent_job"] = previous_job
    try:
        return jobs.submit(payload, idempotency_key)
    except KeyConflict:
        raise HTTPException(409, "Key already used with different content") from None


@router.post("/jobs", status_code=202)
def submit_job(job_id: str = Depends(enqueue)):
    notify(job_id)
    return {"id": job_id}


@router.get("/jobs/{job_id}")
def job_status(job_id: str):
    item = jobs.read(job_id)
    if not item:
        raise HTTPException(404, "Job not found")
    return item


@router.post("/process-email", response_model=EmailResponse)
def process_email(job_id: str = Depends(enqueue)):
    try:
        jobs.run_one(support_graph, job_id)
    except Exception:
        logger.error("Processing failed for job %s", job_id)
        raise HTTPException(503, {"id": job_id, "message": "Processing failed"}) from None
    item = job_status(job_id)
    if item["result"] is None:
        raise HTTPException(409, item)
    if item["status"] == "rejected":
        raise HTTPException(409, "Draft was rejected")
    return item["result"]


@router.get("/emails/{email_id}")
def get_email(email_id: str, db_service=Depends(database)):
    """Retrieve email by ID from database."""
    try:
        email = db_service.get_email(email_id)
        if not email:
            raise HTTPException(status_code=404, detail="Email not found")
        return {
            "id": email.id,
            "email_from": email.email_from,
            "email_subject": email.email_subject,
            "email_body": email.email_body,
            "classification": email.classification,
            "generated_response": email.generated_response,
            "requires_human_review": email.requires_human_review,
            "created_at": email.created_at.isoformat(),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving email {email_id}: {str(e)}")
        raise HTTPException(status_code=500, detail="Error retrieving email")


@router.get("/emails")
def list_emails(limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0), db_service=Depends(database)):
    """List emails from database with pagination.

    Query parameters:
    - limit: maximum number of emails to return (default: 100)
    - offset: number of emails to skip (default: 0)
    """
    try:
        records = db_service.get_all_emails(limit=limit, offset=offset)
        emails = [
            {
                "id": record.id,
                "email_from": record.email_from,
                "email_subject": record.email_subject,
                "email_body": record.email_body,
                "classification": record.classification,
                "generated_response": record.generated_response,
                "requires_human_review": record.requires_human_review,
                "created_at": record.created_at.isoformat(),
            }
            for record in records
        ]
        return {"emails": emails, "count": len(emails)}
    except Exception as e:
        logger.error(f"Error retrieving emails: {str(e)}")
        raise HTTPException(status_code=500, detail="Error retrieving emails")


class Decision(BaseModel):
    decision: Literal["approve", "reject"]
    edited_response: str | None = Field(None, max_length=20000)


def require_reviewer(x_review_token: str = Header("")):
    expected = os.getenv("REVIEW_TOKEN", "")
    if not expected or not secrets.compare_digest(expected.encode(), x_review_token.encode()):
        raise HTTPException(403, "Reviewer access required")


@router.post("/jobs/{job_id}/review", dependencies=[Depends(require_reviewer)])
def review(job_id: str, body: Decision):
    try:
        if not jobs.decide(job_id, body.decision, body.edited_response):
            raise HTTPException(409, "No pending review")
    except ValueError:
        raise HTTPException(422, "Review requires a valid draft and matching checkpoint") from None
    return job_status(job_id)


@router.get("/ops/queue", dependencies=[Depends(require_reviewer)])
def queue_counts():
    return jobs.counts()


@router.post("/imports/eml", status_code=202, dependencies=[Depends(require_integration)])
def import_email(raw: bytes = Body(media_type="message/rfc822", max_length=524288),
                 idempotency_key: str = Header(min_length=1, max_length=256)):
    """Import one plaintext email from a trusted mail adapter."""
    try:
        msg = BytesParser(policy=policy.default).parsebytes(raw)
        part = msg.get_body(preferencelist=("plain",))
        if not part or not msg["From"] or not msg["To"]:
            raise ValueError
        body = part.get_content()
        if not body.strip():
            raise ValueError
        request = EmailRequest(email_from=msg["From"].addresses[0].addr_spec,
                               email_to=msg["To"].addresses[0].addr_spec,
                               email_subject=str(msg["Subject"] or ""),
                               email_body=body)
    except (ValueError, IndexError, AttributeError, UnicodeError, LookupError):
        raise HTTPException(422, "Expected From, To and a plain text message") from None
    return submit_job(enqueue(request, None, idempotency_key))


class Style(BaseModel):
    style: Literal["brief", "detailed", "formal", "friendly"]


@router.put("/preferences/{customer}", dependencies=[Depends(require_reviewer)])
def set_preference(customer: str, body: Style):
    return {"style": jobs.preference(customer, body.style)}


@router.get("/preferences/{customer}", dependencies=[Depends(require_reviewer)])
def get_preference(customer: str):
    return {"style": jobs.preference(customer)}


@router.post("/providers/{provider}/{record_id}", dependencies=[
    Depends(require_integration), Depends(require_reviewer)])
def fetch_record(provider: Literal["gmail", "outlook", "hubspot", "zendesk"], record_id: str):
    from src.integrations import lookup
    import httpx
    try:
        record = lookup(provider, record_id)
        if provider in ("gmail", "outlook"):
            return import_email(record, provider + ":" + record_id)
        return record
    except (ValueError, KeyError, httpx.HTTPError):
        raise HTTPException(502, "Provider unavailable or not configured") from None


@router.get("/ops/usage", dependencies=[Depends(require_reviewer)])
def usage():
    from src.ops import lock, totals
    with lock:
        return {model: row.copy() for model, row in totals.items()}
