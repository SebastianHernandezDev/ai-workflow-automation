"""Work queue on ``processing_jobs`` (design G-3, G-4, G-5).

Each method runs in its own short transaction. Processing happens between
``claim`` and ``complete``/``fail``, outside any transaction. Both closing
methods re-check that the job is still owned by this worker, so a worker whose
job was declared orphaned and handed to another one cannot write a result.
"""

import random
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    Document,
    ExtractionResult,
    ProcessingError,
    ProcessingJob,
    ValidationIssue,
)
from app.domain.enums import (
    DocumentStatus,
    ErrorStage,
    JobStatus,
    Profile,
    SourceType,
    ValidationStatus,
)
from app.llm.prompts import SourceContext
from app.processing.errors import ProcessingFailure
from app.services.extraction import ExtractionOutcome, ExtractionRun
from app.services.validation import ValidationReport

JITTER_RATIO = 0.2


@dataclass(frozen=True, slots=True)
class ClaimedJob:
    job_id: uuid.UUID
    document_id: uuid.UUID
    attempt: int
    max_attempts: int
    profile: Profile
    source_type: SourceType
    mime_type: str | None
    storage_path: str | None
    message_text: str | None
    # Metadata that reaches the prompt (messages only).
    context: SourceContext | None = None


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    base_delay_seconds: float
    max_delay_seconds: float

    def delay(self, attempt: int) -> float:
        """Exponential backoff with up to 20 % random jitter."""
        base = min(self.base_delay_seconds * 2 ** (attempt - 1), self.max_delay_seconds)
        # Jitter only spreads retries in time; it is not a security value.
        return base * (1 + random.uniform(0, JITTER_RATIO))  # noqa: S311


class JobQueue(Protocol):
    def claim(self) -> ClaimedJob | None: ...

    def complete(
        self,
        job: ClaimedJob,
        normalized_text: str,
        run: ExtractionRun,
        report: ValidationReport | None,
    ) -> bool: ...

    def fail(self, job: ClaimedJob, failure: ProcessingFailure) -> bool: ...

    def requeue_orphans(self) -> int: ...


def _source_context(document: Document) -> SourceContext | None:
    if document.source_type is not SourceType.MESSAGE:
        return None
    metadata = document.source_metadata or {}
    return SourceContext(
        sender=metadata.get("sender"),
        subject=metadata.get("subject"),
        # The time this service received the message.
        received_at=document.created_at,
    )


# Stage 8 design, V-2: the single status table of the schema design.
DOCUMENT_STATUS = {
    ValidationStatus.VALID: DocumentStatus.COMPLETED,
    ValidationStatus.RULE_VIOLATIONS: DocumentStatus.NEEDS_REVIEW,
    ValidationStatus.INVALID_SCHEMA: DocumentStatus.FAILED,
}


def _result_row(
    job: ClaimedJob, outcome: ExtractionOutcome, status: ValidationStatus
) -> ExtractionResult:
    return ExtractionResult(
        document_id=job.document_id,
        job_id=job.job_id,
        profile=job.profile,
        schema_version=outcome.schema_version,
        prompt_version=outcome.prompt_version,
        llm_provider=outcome.llm_provider,
        llm_model=outcome.llm_model,
        call_kind=outcome.call_kind,
        raw_output=outcome.raw_output,
        data=outcome.data,
        validation_status=status,
        stop_reason=outcome.stop_reason,
        input_tokens=outcome.input_tokens,
        output_tokens=outcome.output_tokens,
        latency_ms=outcome.latency_ms,
        estimated_cost_usd=outcome.estimated_cost_usd,
    )


class PostgresJobQueue:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        worker_id: str,
        retry: RetryPolicy,
        lock_timeout_seconds: int,
    ) -> None:
        self.session_factory = session_factory
        self.worker_id = worker_id
        self.retry = retry
        self.lock_timeout = timedelta(seconds=lock_timeout_seconds)

    def claim(self) -> ClaimedJob | None:
        with self.session_factory.begin() as db:
            job = db.scalars(
                select(ProcessingJob)
                .where(ProcessingJob.status == JobStatus.QUEUED)
                .where(ProcessingJob.run_after <= func.now())
                .order_by(ProcessingJob.run_after)
                .limit(1)
                # Rows locked by another worker's claim are skipped, not waited for.
                .with_for_update(skip_locked=True)
            ).one_or_none()
            if job is None:
                return None
            document = db.get_one(Document, job.document_id, with_for_update=True)
            job.status = JobStatus.RUNNING
            job.attempts += 1
            job.locked_by = self.worker_id
            job.locked_at = func.now()
            document.status = DocumentStatus.PROCESSING
            db.flush()
            return ClaimedJob(
                job_id=job.id,
                document_id=document.id,
                attempt=job.attempts,
                max_attempts=job.max_attempts,
                profile=document.profile,
                source_type=document.source_type,
                mime_type=document.mime_type,
                storage_path=document.storage_path,
                message_text=(
                    document.normalized_text if document.source_type is SourceType.MESSAGE else None
                ),
                context=_source_context(document),
            )

    def complete(
        self,
        job: ClaimedJob,
        normalized_text: str,
        run: ExtractionRun,
        report: ValidationReport | None,
    ) -> bool:
        """Results, issues, errors and document status in one transaction (V-11)."""
        with self.session_factory.begin() as db:
            owned = self._lock_if_owned(db, job)
            if owned is None:
                return False
            document = db.get_one(Document, job.document_id, with_for_update=True)
            final = run.final
            final_status = report.status if report is not None else final.validation_status
            rows = [
                _result_row(
                    job, outcome, final_status if outcome is final else outcome.validation_status
                )
                for outcome in run.outcomes
            ]
            db.add_all(rows)
            db.flush()
            current = rows[-1]
            for issue in report.issues if report is not None else ():
                db.add(
                    ValidationIssue(
                        result_id=current.id,
                        field_path=issue.field_path,
                        code=issue.code,
                        severity=issue.severity,
                        message=issue.message,
                        details=issue.details,
                    )
                )
            # Status and current result in the same UPDATE (ck_documents_result_required).
            document.normalized_text = normalized_text
            document.current_result_id = current.id
            document.status = DOCUMENT_STATUS[final_status]
            if final.issue is not None:
                # The calls worked but the output is unusable: recorded, not retried.
                db.add(
                    ProcessingError(
                        document_id=job.document_id,
                        job_id=job.job_id,
                        stage=final.issue.stage,
                        error_code=final.issue.code,
                        message=final.issue.message,
                        retryable=False,
                        details={
                            "attempt": owned.attempts,
                            "result_id": str(current.id),
                            "calls": len(rows),
                        },
                    )
                )
            failed = final_status is ValidationStatus.INVALID_SCHEMA
            self._release(owned, JobStatus.FAILED if failed else JobStatus.SUCCEEDED)
            return True

    def fail(self, job: ClaimedJob, failure: ProcessingFailure) -> bool:
        with self.session_factory.begin() as db:
            owned = self._lock_if_owned(db, job)
            if owned is None:
                return False
            self._record_failure(db, owned, failure)
            return True

    def requeue_orphans(self) -> int:
        """Recover running jobs whose lock is older than the lock timeout."""
        with self.session_factory.begin() as db:
            orphans = db.scalars(
                select(ProcessingJob)
                .where(ProcessingJob.status == JobStatus.RUNNING)
                .where(ProcessingJob.locked_at < func.now() - self.lock_timeout)
                .with_for_update(skip_locked=True)
            ).all()
            lost = ProcessingFailure(
                "WORKER_LOST",
                ErrorStage.PERSISTENCE,
                "The worker processing this job stopped responding.",
                retryable=True,
            )
            for job in orphans:
                self._record_failure(db, job, lost)
            return len(orphans)

    def _lock_if_owned(self, db: Session, job: ClaimedJob) -> ProcessingJob | None:
        return db.scalars(
            select(ProcessingJob)
            .where(ProcessingJob.id == job.job_id)
            .where(ProcessingJob.status == JobStatus.RUNNING)
            .where(ProcessingJob.locked_by == self.worker_id)
            .where(ProcessingJob.attempts == job.attempt)
            .with_for_update()
        ).one_or_none()

    def _record_failure(self, db: Session, job: ProcessingJob, failure: ProcessingFailure) -> None:
        db.add(
            ProcessingError(
                document_id=job.document_id,
                job_id=job.id,
                stage=failure.stage,
                error_code=failure.code,
                message=failure.message,
                retryable=failure.retryable,
                details={"attempt": job.attempts, "max_attempts": job.max_attempts},
            )
        )
        document = db.get_one(Document, job.document_id, with_for_update=True)
        if failure.retryable and job.attempts < job.max_attempts:
            delay = timedelta(seconds=self.retry.delay(job.attempts))
            self._release(job, JobStatus.QUEUED)
            job.run_after = func.now() + delay
            document.status = DocumentStatus.QUEUED
        else:
            self._release(job, JobStatus.FAILED)
            document.status = DocumentStatus.FAILED

    @staticmethod
    def _release(job: ProcessingJob, status: JobStatus) -> None:
        # Status and lock change together (ck_processing_jobs_lock_consistent).
        job.status = status
        job.locked_by = None
        job.locked_at = None
