"""Short database transactions around slow, retryable model calls."""
import hashlib
import json
import time
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from src.db.database import SessionLocal
from src.db.models import EmailJob, EmailRecord, Preference
from src.schemas.email import EmailResponse


class KeyConflict(Exception):
    pass


class Jobs:
    def __init__(self, sessions=SessionLocal, clock=time.time):
        self.sessions = sessions
        self.clock = clock

    def submit(self, payload, key=None):
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        digest = hashlib.sha256(raw).hexdigest()
        job_id = hashlib.sha256(key.encode()).hexdigest() if key else str(uuid4())
        with self.sessions.begin() as db:
            insert = postgres_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
            statement = insert(EmailJob).values(id=job_id, fingerprint=digest, payload=payload)
            db.execute(statement.on_conflict_do_nothing(index_elements=["id"]))
            if db.get(EmailJob, job_id).fingerprint != digest:
                raise KeyConflict
        return job_id

    def read(self, job_id):
        with self.sessions() as db:
            job = db.get(EmailJob, job_id)
            if job:
                return dict(id=job.id, status=job.status, result=job.result)

    def run_one(self, graph, job_id=None):
        now = self.clock()
        owner = str(uuid4())
        ready = (EmailJob.status.in_(["queued", "running"]),
                 EmailJob.available_at <= now)
        with self.sessions.begin() as db:
            if job_id is None:
                query = select(EmailJob.id).where(*ready).order_by(
                    EmailJob.created_at, EmailJob.id).limit(1)
                if db.get_bind().dialect.name == "postgresql":
                    query = query.with_for_update(skip_locked=True)
                job_id = db.scalar(query)
            if not job_id:
                return False
            claim = db.execute(update(EmailJob).where(EmailJob.id == job_id, *ready)
                               .values(owner=owner, status="running",
                                       available_at=now + 600,
                                       attempts=EmailJob.attempts + 1))
            if not claim.rowcount:
                return False
            job = db.get(EmailJob, job_id)
            payload, attempt = dict(job.payload), job.attempts
            if payload.get("customer_id"):
                profile = db.get(Preference, payload["customer_id"])
                if profile:
                    payload["preferences"] = profile.style

        owned = (EmailJob.id == job_id, EmailJob.owner == owner)
        try:
            if attempt > 3:
                raise RuntimeError("Lease expired after final attempt")
            from src.graph.durable import execute
            from src.ops import tracer
            with tracer.start_as_current_span("email.process", record_exception=False,
                                              set_status_on_exception=False) as span:
                span.set_attribute("attempt", attempt)
                state = execute(graph, job_id, dict(payload))
                span.set_attribute("review", bool(state.get("requires_human_review")))
                span.set_attribute("specialist", state.get("specialist") or "unknown")
            if state.get("errors"):
                state = {**state, "errors": ["Workflow step failed. Review required."]}
            response = EmailResponse.model_validate({
                **state, "email_id": job_id,
                "email_subject": "Re: " + payload["email_subject"],
                "generated_response": state.get("generated_response") or "",
                "requires_human_review": bool(state.get("requires_human_review")
                                              or state.get("errors")
                                              or not (state.get("generated_response") or "").strip()),
            })
        except Exception:
            with self.sessions.begin() as db:
                db.execute(update(EmailJob).where(*owned).values(
                    status="failed" if attempt >= 3 else "queued",
                    available_at=self.clock() + 2 ** min(attempt, 3), owner=None))
            raise

        with self.sessions.begin() as db:
            saved = db.execute(update(EmailJob).where(*owned).values(
                status="review" if response.requires_human_review else "completed",
                result=response.model_dump(mode="json"), owner=None))
            if saved.rowcount:
                db.add(EmailRecord(
                    id=job_id, email_from=payload["email_from"],
                    email_subject=payload["email_subject"], email_body=payload["email_body"],
                    classification=response.email_classification,
                    generated_response=response.generated_response,
                    requires_human_review=response.requires_human_review))
        return True

    def decide(self, job_id, decision, edited=None):
        """Complete a pending draft exactly once. Never send an email."""
        with self.sessions.begin() as db:
            status = "completed" if decision == "approve" else "rejected"
            if decision not in {"approve", "reject"}:
                raise ValueError("Invalid decision")
            changed = db.execute(update(EmailJob).where(
                EmailJob.id == job_id, EmailJob.status == "review"
            ).values(status=status))
            if not changed.rowcount:
                return False
            job = db.get(EmailJob, job_id)
            result = dict(job.result)
            if edited is not None and decision == "approve":
                result["generated_response"] = edited.strip()
            if decision == "approve" and not result["generated_response"].strip():
                raise ValueError("Empty draft")
            if decision == "approve":
                from src.graph.durable import resume
                resume(job_id, result["generated_response"])
            if decision == "reject":
                result["generated_response"] = ""
            result["requires_human_review"] = False
            result["processing_steps"] = (result.get("processing_steps") or []) + [decision]
            result["suggested_actions"] = ["Ready for delivery" if status == "completed"
                                           else "Do not send"]
            job.result = result
            record = db.get(EmailRecord, job_id)
            record.requires_human_review = False
            record.generated_response = result["generated_response"]
            return True

    def counts(self):
        with self.sessions() as db:
            return dict(db.execute(select(EmailJob.status, func.count())
                                   .group_by(EmailJob.status)).all())

    def approved_context(self, job_id, payload):
        with self.sessions() as db:
            job = db.get(EmailJob, job_id)
            if not job or job.status != "completed":
                return None
            if (job.result.get("processing_steps") or [])[-1:] != ["approve"]:
                return None
            for field in ("email_from", "email_to", "customer_id"):
                if job.payload.get(field) != payload.get(field):
                    return None
            history = [job.result["generated_response"][:900]]
            while len(history) < 3 and job.payload.get("parent_job"):
                job = db.get(EmailJob, job.payload["parent_job"])
                if (not job or job.status != "completed" or
                        (job.result.get("processing_steps") or [])[-1:] != ["approve"] or
                        any(job.payload.get(k) != payload.get(k)
                            for k in ("email_from", "email_to", "customer_id"))):
                    break
                history.append(job.result["generated_response"][:900])
            return "\n---\n".join(reversed(history))

    def preference(self, customer, style=None):
        with self.sessions.begin() as db:
            if style:
                db.merge(Preference(customer=customer, style=style))
                return style
            row = db.get(Preference, customer)
            return row.style if row else None
