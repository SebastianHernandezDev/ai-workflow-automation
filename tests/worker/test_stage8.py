"""V-01, V-04 and V-05 end to end: validation, statuses, persistence and the API."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.models import ValidationIssue
from app.domain.enums import CallKind, DocumentStatus, Severity, ValidationStatus
from app.llm.fake_provider import FakeLLMProvider, fake_response
from app.main import create_app
from app.processing.storage import LocalFileStorage
from app.services.ingestion import IngestionResult
from app.worker.runner import Worker
from tests.llm.samples import as_json, invoice
from tests.worker.test_llm_worker import INVOICE_TEXT
from tests.worker.test_worker import state

Submit = Callable[..., IngestionResult]
DEMO_DOCUMENT = Path(__file__).parents[2] / "scripts" / "samples" / "invoice_synthetic.txt"
API_KEY = "test-api-key-0123456789-abcdefghijklmnop"


@pytest.fixture
def api(engine: Engine, database_url: str, storage: LocalFileStorage) -> Iterator[TestClient]:
    settings = Settings(
        _env_file=None,
        database_url=database_url,
        api_key=API_KEY,
        app_env="test",
        storage_dir=Path("unused"),
    )
    app = create_app(settings, engine=engine, storage=storage)
    with TestClient(app, headers={"X-API-Key": API_KEY}) as client:
        yield client


def issues_of(factory: sessionmaker[Session], result_id: object) -> list[ValidationIssue]:
    with factory() as db:
        return list(
            db.scalars(
                select(ValidationIssue)
                .where(ValidationIssue.result_id == result_id)
                .order_by(ValidationIssue.id)
            )
        )


def test_v01_repaired_answer_completes(
    worker: Worker,
    fake_provider: FakeLLMProvider,
    submit_file: Submit,
    session_factory: sessionmaker[Session],
) -> None:
    fake_provider.responses += [
        fake_response(as_json(invoice(currency="XYZ"))),
        fake_response(as_json(invoice())),
    ]
    document_id = submit_file(INVOICE_TEXT).document.id

    worker.run_once()

    s = state(session_factory, document_id)
    assert s.document.status is DocumentStatus.COMPLETED
    initial, repair = sorted(s.results, key=lambda r: r.id)
    assert (initial.call_kind, repair.call_kind) == (CallKind.INITIAL, CallKind.REPAIR)
    assert initial.validation_status is ValidationStatus.INVALID_SCHEMA
    assert repair.validation_status is ValidationStatus.VALID
    assert s.document.current_result_id == repair.id
    assert s.errors == []  # the repair worked: nothing to report
    # Only warnings on the repaired result (the sample line does not multiply out).
    found = issues_of(session_factory, repair.id)
    assert [(i.code, i.severity) for i in found] == [("INV_LINE_AMOUNT_MISMATCH", Severity.WARNING)]


def test_v04_the_three_final_statuses(
    worker: Worker,
    fake_provider: FakeLLMProvider,
    submit_file: Submit,
    session_factory: sessionmaker[Session],
) -> None:
    """The stage criterion: completed, needs_review and failed with FakeLLMProvider."""
    fake_provider.responses += [
        fake_response(as_json(invoice())),  # valid, warnings only
        fake_response(as_json(invoice(total="1500.00"))),  # rule error
        fake_response("{}"),  # invalid twice
        fake_response("{}"),
    ]
    completed = submit_file(INVOICE_TEXT).document.id
    review = submit_file(INVOICE_TEXT + b" ").document.id
    failed = submit_file(INVOICE_TEXT + b"  ").document.id

    for _ in range(3):
        worker.run_once()

    assert state(session_factory, completed).document.status is DocumentStatus.COMPLETED
    s = state(session_factory, review)
    assert s.document.status is DocumentStatus.NEEDS_REVIEW
    [result] = s.results
    assert result.validation_status is ValidationStatus.RULE_VIOLATIONS
    codes = [i.code for i in issues_of(session_factory, result.id)]
    assert codes == ["INV_LINE_AMOUNT_MISMATCH", "INV_TOTAL_MISMATCH"]
    assert state(session_factory, failed).document.status is DocumentStatus.FAILED


def test_demo_mode_sample_invoice_completes(
    worker: Worker, submit_file: Submit, session_factory: sessionmaker[Session]
) -> None:
    """Demo mode: the fake answer is the extraction of the synthetic sample invoice."""
    document_id = submit_file(DEMO_DOCUMENT.read_bytes()).document.id
    worker.run_once()
    s = state(session_factory, document_id)
    assert s.document.status is DocumentStatus.COMPLETED
    [result] = s.results
    assert result.llm_provider == "fake" and result.llm_model == "fake-llm-v1"
    assert issues_of(session_factory, result.id) == []


def test_demo_mode_other_invoice_goes_to_review(
    worker: Worker, submit_file: Submit, session_factory: sessionmaker[Session]
) -> None:
    """Any other document: its identifiers are not in the source, so a person checks it."""
    document_id = submit_file(b"Invoice 2026-001\nTotal: 110.00 EUR").document.id
    worker.run_once()
    s = state(session_factory, document_id)
    assert s.document.status is DocumentStatus.NEEDS_REVIEW
    [result] = s.results
    codes = [i.code for i in issues_of(session_factory, result.id)]
    assert codes == ["INV_VALUE_NOT_IN_SOURCE"] * 2  # invoice_number, supplier.tax_id


def test_v05_api_returns_data_and_issues(
    worker: Worker,
    fake_provider: FakeLLMProvider,
    submit_file: Submit,
    api: TestClient,
) -> None:
    fake_provider.responses.append(fake_response(as_json(invoice(total="1500.00"))))
    document_id = submit_file(INVOICE_TEXT).document.id
    worker.run_once()

    body = api.get(f"/api/v1/documents/{document_id}").json()

    assert body["status"] == "needs_review"
    current = body["current_result"]
    assert current["validation_status"] == "rule_violations"
    # Amounts travel as exact decimal strings.
    assert current["data"]["total"] == "1500.00"
    assert current["data"]["line_items"][0]["unit_price"] == "0.0049"
    assert [(i["code"], i["severity"], i["field_path"]) for i in current["issues"]] == [
        ("INV_LINE_AMOUNT_MISMATCH", "warning", "line_items[0].amount"),
        ("INV_TOTAL_MISMATCH", "error", "total"),
    ]
    assert set(current["issues"][0]) == {"code", "severity", "field_path", "message"}
    assert body["last_error"] is None


def test_v05_failed_document_exposes_no_data(
    worker: Worker,
    fake_provider: FakeLLMProvider,
    submit_file: Submit,
    api: TestClient,
) -> None:
    fake_provider.responses += [fake_response("{}"), fake_response("{}")]
    document_id = submit_file(INVOICE_TEXT).document.id
    worker.run_once()

    body = api.get(f"/api/v1/documents/{document_id}").json()
    assert body["status"] == "failed"
    assert body["current_result"]["data"] is None
    assert body["current_result"]["issues"] == []
    assert body["last_error"]["error_code"] == "LLM_LOCAL_VALIDATION_FAILED"
