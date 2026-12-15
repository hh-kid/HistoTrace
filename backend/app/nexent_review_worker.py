"""Process the persistent Nexent review queue in a separate process."""

import argparse
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import OperationalError

from app.case_agent_reviews import doctor_grant_at
from app.db import SessionLocal
from app.models import CaseAgentReviewJob, CaseRecord
from app.nexent_review import ReviewError, load_public_scope, review_public_case


log = logging.getLogger(__name__)
run_limit = timedelta(minutes=6)


@dataclass(frozen=True)
class ClaimedJob:
    id: UUID
    case_id: UUID
    requested_by: UUID
    grant_at: datetime
    evidence_sha256: str


def claim_job() -> ClaimedJob | None:
    with SessionLocal.begin() as db:
        db.execute(
            update(CaseAgentReviewJob)
            .where(CaseAgentReviewJob.status == "running",
                   CaseAgentReviewJob.started_at <= func.clock_timestamp() - run_limit)
            .values(status="failed", finished_at=func.clock_timestamp(), error_code="worker_lease_expired")
        )
        job = db.scalar(
            select(CaseAgentReviewJob).where(CaseAgentReviewJob.status == "queued")
            .order_by(CaseAgentReviewJob.created_at, CaseAgentReviewJob.id)
            .limit(1).with_for_update(skip_locked=True)
        )
        if job is None:
            return None
        job.status = "running"
        job.started_at = db.scalar(select(func.clock_timestamp()))
        return ClaimedJob(job.id, job.case_id, job.requested_by, job.grant_at, job.evidence_sha256)


def finish_job(job: ClaimedJob, result: dict | None, error: str | None) -> None:
    with SessionLocal.begin() as db:
        # Grant changes take the same case row lock, so they cannot race publication.
        if db.get(CaseRecord, job.case_id, with_for_update=True) is None:
            return
        if doctor_grant_at(db, job.case_id, job.requested_by, "doctor") != job.grant_at:
            result, error = None, "doctor_grant_changed"
        db.execute(
            update(CaseAgentReviewJob)
            .where(CaseAgentReviewJob.id == job.id, CaseAgentReviewJob.status == "running")
            .values(status="failed" if error is not None else "completed", result=result, error_code=error,
                    finished_at=func.clock_timestamp())
        )


def process_job(job: ClaimedJob, model_id: int | None) -> None:
    result = None
    error = None
    try:
        with SessionLocal() as db:
            grant_at = doctor_grant_at(db, job.case_id, job.requested_by, "doctor")
        if grant_at != job.grant_at:
            raise ReviewError("doctor_grant_changed")
        scope = load_public_scope(case_id=job.case_id)
        result = review_public_case(scope.case_code, model_id=model_id, requested_digest=job.evidence_sha256)
    except ReviewError as exc:
        error = str(exc)
    except Exception:
        log.exception("Unexpected error during review job %s", job.id)
        error = "review_worker_error"
    finish_job(job, result, error)
    log.info("Processed case review job %s", job.id)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-id", type=int)
    args = parser.parse_args()
    if args.model_id is not None and args.model_id <= 0:
        parser.error("--model-id must be positive")
    logging.basicConfig(level=logging.INFO)
    log.info("Nexent case review worker started")
    while True:
        try:
            job = claim_job()
            if job is not None:
                process_job(job, args.model_id)
                continue
        except OperationalError:
            log.warning("Review worker lost its database connection. Retrying.")
        time.sleep(2)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
