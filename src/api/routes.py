"""Email processing and durable job status."""
import logging
import os
import secrets
from typing import Literal

from pydantic import BaseModel, Field

from fastapi import APIRouter, Depends, Header, HTTPException, Query

from src.db.jobs import Jobs, KeyConflict
from src.graph import build_email_support_graph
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


def enqueue(request: EmailRequest, idempotency_key: str | None = Header(
        None, min_length=1, max_length=256)):
    try:
        return jobs.submit(request.model_dump(), idempotency_key)
    except KeyConflict:
        raise HTTPException(409, "Key already used with different content") from None


@router.post("/jobs", status_code=202)
def submit_job(job_id: str = Depends(enqueue)):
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
        raise HTTPException(422, "A nonempty draft is required") from None
    return job_status(job_id)


@router.get("/ops/queue", dependencies=[Depends(require_reviewer)])
def queue_counts():
    return jobs.counts()
