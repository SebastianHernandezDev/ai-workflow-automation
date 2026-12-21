"""T-04 to T-08: integrity rules enforced by PostgreSQL itself."""

import re
import threading
import uuid
from collections.abc import Callable
from enum import StrEnum
from typing import Any

import psycopg
import pytest
from sqlalchemy import Engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import (
    Document,
    ExtractionResult,
    ProcessingError,
    ProcessingJob,
    ValidationIssue,
)
from app.domain.enums import (
    CallKind,
    DocumentStatus,
    ErrorStage,
    JobStatus,
    Profile,
    Severity,
    SourceType,
    ValidationStatus,
)
from tests.fixtures.database import (
    add_document_with_result,
    make_file_document,
    make_job,
    make_message_document,
    make_result,
)


def _insert_raw(db: Session, table: str, values: dict[str, Any]) -> None:
    """INSERT bypassing the ORM, so invalid enum strings reach the database."""
    columns = ", ".join(values)
    params = ", ".join(f":{key}" for key in values)
    # Table and column names come from constants in this module, values are bound.
    sql = f"INSERT INTO {table} ({columns}) VALUES ({params})"  # noqa: S608
    db.execute(text(sql), values)


def constraint_name(error: IntegrityError) -> str | None:
    """Name of the constraint that PostgreSQL reported as violated."""
    assert isinstance(error.orig, psycopg.Error)
    return error.orig.diag.constraint_name


def _assert_rejected(db: Session, constraint: str | set[str], action: Callable[[], None]) -> None:
    """``action`` must fail with an IntegrityError raised by ``constraint``.

    A set is accepted when a value necessarily breaks more than one rule;
    PostgreSQL reports the first failing CHECK in name order.
    """
    expected = {constraint} if isinstance(constraint, str) else constraint
    with pytest.raises(IntegrityError) as excinfo, db.begin_nested():
        action()
    assert constraint_name(excinfo.value) in expected


# --------------------------------------------------------------------- T-04
# One case per CHECK constraint: a valid row is accepted, an invalid one is
# rejected by exactly that constraint.


def _document_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "source_type": "message",
        "profile": "customer_message",
        "size_bytes": 10,
        "content_sha256": uuid.uuid4().hex * 2,
    }
    row.update(overrides)
    return row


DOCUMENT_CHECKS: list[tuple[str | set[str], dict[str, Any]]] = [
    # An unknown source type also fails ck_documents_source_fields, which
    # PostgreSQL evaluates first; T-08 checks the allowed list on its own.
    (
        {"ck_documents_source_type_allowed", "ck_documents_source_fields"},
        {"source_type": "email"},
    ),
    ("ck_documents_profile_allowed", {"profile": "receipt"}),
    ("ck_documents_status_allowed", {"status": "done"}),
    ("ck_documents_size_bytes_positive", {"size_bytes": 0}),
    ("ck_documents_content_sha256_format", {"content_sha256": "A" * 64}),
    ("ck_documents_source_fields", {"source_type": "file"}),
    ("ck_documents_source_fields", {"storage_path": "documents/x.txt"}),
    ("ck_documents_result_required", {"status": "completed"}),
    ("ck_documents_result_required", {"status": "needs_review"}),
]


@pytest.mark.parametrize(("constraint", "bad_values"), DOCUMENT_CHECKS)
def test_t04_document_checks(
    session: Session, constraint: str | set[str], bad_values: dict[str, Any]
) -> None:
    _insert_raw(session, "documents", _document_row())  # valid row is accepted
    _assert_rejected(
        session, constraint, lambda: _insert_raw(session, "documents", _document_row(**bad_values))
    )


JOB_CHECKS = [
    ("ck_processing_jobs_status_allowed", {"status": "paused"}),
    ("ck_processing_jobs_attempts_range", {"attempts": -1}),
    ("ck_processing_jobs_attempts_range", {"attempts": 4, "max_attempts": 3}),
    ("ck_processing_jobs_max_attempts_positive", {"max_attempts": 0, "attempts": 0}),
    ("ck_processing_jobs_lock_consistent", {"status": "running"}),
    ("ck_processing_jobs_lock_consistent", {"locked_by": "worker-1", "locked_at": "now"}),
    (
        "ck_processing_jobs_lock_consistent",
        {"status": "running", "locked_by": "worker-1"},
    ),
]


@pytest.mark.parametrize(("constraint", "bad_values"), JOB_CHECKS)
def test_t04_job_checks(session: Session, constraint: str, bad_values: dict[str, Any]) -> None:
    document = make_message_document()
    session.add(document)
    session.flush()
    # Valid: a running job with a complete lock.
    _insert_raw(
        session,
        "processing_jobs",
        {
            "document_id": document.id,
            "status": "running",
            "locked_by": "worker-1",
            "locked_at": "now",
        },
    )
    session.execute(
        text("UPDATE processing_jobs SET status = 'succeeded', locked_by = NULL, locked_at = NULL")
    )
    row = {"document_id": document.id, **bad_values}
    _assert_rejected(session, constraint, lambda: _insert_raw(session, "processing_jobs", row))


RESULT_CHECKS = [
    ("ck_extraction_results_profile_allowed", {"profile": "receipt"}),
    ("ck_extraction_results_call_kind_allowed", {"call_kind": "retry"}),
    ("ck_extraction_results_validation_status_allowed", {"validation_status": "ok"}),
    ("ck_extraction_results_data_matches_status", {"data": None}),
    (
        "ck_extraction_results_data_matches_status",
        {"validation_status": "invalid_schema"},
    ),
    ("ck_extraction_results_input_tokens_non_negative", {"input_tokens": -1}),
    ("ck_extraction_results_output_tokens_non_negative", {"output_tokens": -1}),
    ("ck_extraction_results_latency_ms_non_negative", {"latency_ms": -1}),
    ("ck_extraction_results_estimated_cost_usd_non_negative", {"estimated_cost_usd": -0.01}),
]


@pytest.mark.parametrize(("constraint", "bad_values"), RESULT_CHECKS)
def test_t04_result_checks(session: Session, constraint: str, bad_values: dict[str, Any]) -> None:
    _, job, _ = add_document_with_result(session)
    base: dict[str, Any] = {
        "document_id": job.document_id,
        "job_id": job.id,
        "profile": "invoice",
        "schema_version": "1.0",
        "prompt_version": "1.0",
        "llm_provider": "fake",
        "llm_model": "fake-model",
        "call_kind": "repair",
        "raw_output": "not json",
        "data": None,
        "validation_status": "invalid_schema",
    }
    _insert_raw(session, "extraction_results", base)  # valid: unparseable output
    row = {**base, "validation_status": "valid", "data": '{"total": "1.00"}', **bad_values}
    _assert_rejected(session, constraint, lambda: _insert_raw(session, "extraction_results", row))


@pytest.mark.parametrize(
    ("constraint", "bad_values"),
    [
        ("ck_validation_issues_severity_allowed", {"severity": "info"}),
        ("ck_validation_issues_code_format", {"code": "e_lg"}),
        ("ck_validation_issues_code_format", {"code": "AB"}),
    ],
)
def test_t04_issue_checks(session: Session, constraint: str, bad_values: dict[str, Any]) -> None:
    _, _, result = add_document_with_result(session)
    base = {"result_id": result.id, "code": "E_LG", "severity": "error", "message": "x"}
    _insert_raw(session, "validation_issues", base)
    _assert_rejected(
        session,
        constraint,
        lambda: _insert_raw(session, "validation_issues", {**base, **bad_values}),
    )


@pytest.mark.parametrize(
    ("constraint", "bad_values"),
    [
        ("ck_processing_errors_stage_allowed", {"stage": "network"}),
        ("ck_processing_errors_error_code_format", {"error_code": "llm-timeout"}),
    ],
)
def test_t04_error_checks(session: Session, constraint: str, bad_values: dict[str, Any]) -> None:
    document = make_message_document()
    session.add(document)
    session.flush()
    base = {
        "document_id": document.id,
        "stage": "llm",
        "error_code": "LLM_TIMEOUT",
        "message": "The language model did not answer in time.",
        "retryable": True,
    }
    _insert_raw(session, "processing_errors", base)
    _assert_rejected(
        session,
        constraint,
        lambda: _insert_raw(session, "processing_errors", {**base, **bad_values}),
    )


def test_t04_duplicate_content_per_profile_rejected(session: Session) -> None:
    first = make_message_document()
    session.add(first)
    session.flush()
    duplicate = make_message_document(content_sha256=first.content_sha256)

    def add_duplicate() -> None:
        session.add(duplicate)
        session.flush()

    _assert_rejected(session, "uq_documents_profile_content_sha256", add_duplicate)


def test_t04_every_check_constraint_is_exercised(engine: Engine) -> None:
    """Guard: a CHECK added later without a T-04 case makes this test fail."""
    tested: set[str] = set()
    for cases in (DOCUMENT_CHECKS, JOB_CHECKS, RESULT_CHECKS):
        for name, _ in cases:
            tested |= {name} if isinstance(name, str) else name
    tested |= {
        "ck_validation_issues_severity_allowed",
        "ck_validation_issues_code_format",
        "ck_processing_errors_stage_allowed",
        "ck_processing_errors_error_code_format",
    }
    inspector = inspect(engine)
    in_database = {
        check["name"]
        for table in inspector.get_table_names()
        for check in inspector.get_check_constraints(table)
    }
    assert in_database == tested


# --------------------------------------------------------------------- T-05


def test_t05_delete_document_cascades(session: Session) -> None:
    document, job, result = add_document_with_result(session)
    session.add(
        ValidationIssue(result_id=result.id, code="E_LG", severity=Severity.WARNING, message="x")
    )
    session.add(
        ProcessingError(
            document_id=document.id,
            job_id=job.id,
            stage=ErrorStage.LLM,
            error_code="LLM_TIMEOUT",
            message="The language model did not answer in time.",
            retryable=True,
        )
    )
    document.current_result_id = result.id
    document.status = DocumentStatus.COMPLETED
    session.flush()

    session.delete(document)
    session.flush()

    for model in (Document, ProcessingJob, ExtractionResult, ValidationIssue, ProcessingError):
        assert session.scalars(select(model)).all() == [], model.__name__


# --------------------------------------------------------------------- T-06


def test_t06_current_result_must_belong_to_document(session: Session) -> None:
    _, _, foreign_result = add_document_with_result(session)
    other = make_message_document()
    session.add(other)
    session.flush()

    def point_to_foreign_result() -> None:
        other.current_result_id = foreign_result.id
        session.flush()

    _assert_rejected(
        session, "fk_documents_current_result_id_extraction_results", point_to_foreign_result
    )


def test_t06_result_job_must_belong_to_document(session: Session) -> None:
    _, foreign_job, _ = add_document_with_result(session)
    other = make_file_document()
    session.add(other)
    session.flush()
    mixed = make_result(foreign_job, document_id=other.id)

    def add_mixed() -> None:
        session.add(mixed)
        session.flush()

    _assert_rejected(session, "fk_extraction_results_job_id_processing_jobs", add_mixed)


def test_t06_error_job_must_belong_to_document(session: Session) -> None:
    _, foreign_job, _ = add_document_with_result(session)
    other = make_message_document()
    session.add(other)
    session.flush()
    error = ProcessingError(
        document_id=other.id,
        job_id=foreign_job.id,
        stage=ErrorStage.LLM,
        error_code="LLM_TIMEOUT",
        message="x",
        retryable=False,
    )

    def add_error() -> None:
        session.add(error)
        session.flush()

    _assert_rejected(session, "fk_processing_errors_job_id_processing_jobs", add_error)


# --------------------------------------------------------------------- T-07


def test_t07_one_active_job_per_document(session: Session) -> None:
    document = make_message_document()
    session.add(document)
    session.flush()
    session.add(make_job(document))
    session.flush()

    def add_second() -> None:
        session.add(make_job(document))
        session.flush()

    _assert_rejected(session, "uq_processing_jobs_document_id_active", add_second)

    # Finished jobs do not count: retries after a failure are allowed.
    session.execute(text("UPDATE processing_jobs SET status = 'failed'"))
    session.add(make_job(document))
    session.flush()


def test_t07_one_active_job_under_concurrency(engine: Engine, committed_session: Session) -> None:
    document = make_message_document()
    committed_session.add(document)
    committed_session.commit()

    outcome: dict[str, BaseException | None] = {}

    def second_insert() -> None:
        # Must block on the unique index until the first transaction ends.
        with engine.connect() as second:
            try:
                with second.begin():
                    second.execute(text("SET LOCAL lock_timeout = '10s'"))
                    second.execute(
                        text("INSERT INTO processing_jobs (document_id) VALUES (:d)"),
                        {"d": document.id},
                    )
                outcome["error"] = None
            except Exception as exc:  # reported to the main thread
                outcome["error"] = exc

    thread = threading.Thread(target=second_insert)
    with engine.connect() as first:
        first_tx = first.begin()
        try:
            first.execute(
                text("INSERT INTO processing_jobs (document_id) VALUES (:d)"),
                {"d": document.id},
            )
            thread.start()
            thread.join(timeout=1)
            waited = thread.is_alive()
            first_tx.commit()
        finally:
            if first_tx.is_active:
                first_tx.rollback()
    thread.join(timeout=15)

    assert waited, "the second insert did not wait for the first transaction"
    error = outcome.get("error")
    assert isinstance(error, IntegrityError), f"expected IntegrityError, got {error!r}"
    assert constraint_name(error) == "uq_processing_jobs_document_id_active"


# --------------------------------------------------------------------- T-08

ENUM_CHECKS: list[tuple[str, str, type[StrEnum]]] = [
    ("documents", "source_type", SourceType),
    ("documents", "profile", Profile),
    ("documents", "status", DocumentStatus),
    ("processing_jobs", "status", JobStatus),
    ("extraction_results", "profile", Profile),
    ("extraction_results", "call_kind", CallKind),
    ("extraction_results", "validation_status", ValidationStatus),
    ("validation_issues", "severity", Severity),
    ("processing_errors", "stage", ErrorStage),
]


@pytest.mark.parametrize(("table", "column", "enum_cls"), ENUM_CHECKS)
def test_t08_enum_checks_match_python_enums(
    session: Session, table: str, column: str, enum_cls: type[StrEnum]
) -> None:
    definition = session.execute(
        text(
            "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
            " JOIN pg_class t ON t.oid = c.conrelid"
            " WHERE t.relname = :table AND c.conname = :name AND c.contype = 'c'"
        ),
        {"table": table, "name": f"ck_{table}_{column}_allowed"},
    ).scalar_one_or_none()
    assert definition is not None, f"missing CHECK for {table}.{column}"
    allowed = set(re.findall(r"'([^']*)'::", definition))
    assert allowed == {member.value for member in enum_cls}
