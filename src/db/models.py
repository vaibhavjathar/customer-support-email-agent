"""SQLAlchemy models for the application."""
from datetime import datetime, timezone

from sqlalchemy import JSON, Float, Integer, Boolean, Column, DateTime, String, Text

from src.db.database import Base


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class EmailRecord(Base):
    """Email record model for audit trail persistence."""

    __tablename__ = "email_records"

    id = Column(String, primary_key=True, index=True)
    email_from = Column(String, index=True)
    email_subject = Column(String, index=True)
    email_body = Column(Text)
    classification = Column(String, index=True)
    generated_response = Column(Text)
    requires_human_review = Column(Boolean, default=False)
    created_at = Column(DateTime, default=utc_now, index=True)

    def __repr__(self):
        return f"<EmailRecord(id={self.id}, from={self.email_from}, classification={self.classification})>"



class EmailJob(Base):
    """Durable inbox. Only the current lease owner can publish a result."""

    __tablename__ = "email_jobs"

    id = Column(String, primary_key=True)
    fingerprint = Column(String, nullable=False)
    payload = Column(JSON, nullable=False)
    status = Column(String, nullable=False, default="queued", index=True)
    owner = Column(String)
    available_at = Column(Float, nullable=False, default=0, index=True)
    attempts = Column(Integer, nullable=False, default=0)
    result = Column(JSON)
    created_at = Column(DateTime, default=utc_now, nullable=False)


class Preference(Base):
    __tablename__ = "reply_preferences"
    customer = Column(String, primary_key=True)
    style = Column(String, nullable=False)
