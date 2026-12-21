"""A-01 to A-13: the REST API against PostgreSQL 18."""

import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db import repositories
from app.db.models import Document, ProcessingJob
from app.domain.enums import DocumentStatus, JobStatus
from app.main import MULTIPART_OVERHEAD_BYTES, create_app
from tests.api.conftest import MAX_UPLOAD_BYTES

PDF = b"%PDF-1.7\n1 0 obj << /Type /Catalog >> endobj\ntrailer << >>\n%%EOF\n"
INVOICE_TXT = b"INVOICE 2026-001\nTotal: 110.00 EUR\n"


def upload(
    client: TestClient,
    content: bytes,
    *,
    filename: str = "invoice.txt",
    profile: str = "invoice",
) -> Any:
    return client.post(
        "/api/v1/documents",
        files={"file": (filename, content, "application/octet-stream")},
        data={"profile": profile},
    )


def message(client: TestClient, body: str = "My order #123 has not arrived.") -> Any:
    return client.post(
        "/api/v1/messages",
        json={"sender": "customer@example.com", "subject": "Late order", "body": body},
    )


def stored_files(storage_dir: Path) -> list[Path]:
    if not storage_dir.exists():
        return []
    return [p for p in storage_dir.rglob("*") if p.is_file()]


def assert_problem(response: Any, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    body: dict[str, Any] = response.json()
    assert body["status"] == status
    assert body["code"] == code
    assert body["request_id"] == response.headers["X-Request-ID"]
    return body


# --------------------------------------------------------------------- A-01


@pytest.mark.parametrize(
    ("content", "filename", "mime_type", "extension"),
    [
        (INVOICE_TXT, "invoice.txt", "text/plain", ".txt"),
        (PDF, "invoice.pdf", "application/pdf", ".pdf"),
    ],
)
def test_a01_upload_is_accepted_and_queued(
    client: TestClient,
    session: Session,
    storage_dir: Path,
    content: bytes,
    filename: str,
    mime_type: str,
    extension: str,
) -> None:
    response = upload(client, content, filename=filename)

    assert response.status_code == 202, response.text
    body = response.json()
    assert response.headers["Location"] == f"/api/v1/documents/{body['id']}"
    assert body["status"] == "queued"
    assert body["duplicate"] is False
    assert body["mime_type"] == mime_type
    assert "storage_path" not in body and "normalized_text" not in body

    document = session.get(Document, uuid.UUID(body["id"]))
    assert document is not None and document.status is DocumentStatus.QUEUED
    jobs = session.scalars(
        select(ProcessingJob).where(ProcessingJob.document_id == document.id)
    ).all()
    assert [job.status for job in jobs] == [JobStatus.QUEUED]
    assert document.storage_path is not None and document.storage_path.endswith(extension)
    assert (storage_dir / document.storage_path).read_bytes() == content


# --------------------------------------------------------------------- A-02


def test_a02_message_is_accepted_without_a_file(
    client: TestClient, session: Session, storage_dir: Path
) -> None:
    response = message(client)

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["source_type"] == "message"
    assert body["profile"] == "customer_message"
    document = session.get(Document, uuid.UUID(body["id"]))
    assert document is not None and document.storage_path is None
    assert document.source_metadata == {
        "sender": "customer@example.com",
        "subject": "Late order",
    }
    assert stored_files(storage_dir) == []


# --------------------------------------------------------------------- A-03


def test_a03_duplicate_upload_returns_existing_document(
    client: TestClient, session: Session
) -> None:
    first = upload(client, INVOICE_TXT)
    second = upload(client, INVOICE_TXT, filename="renamed.txt")

    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["duplicate"] is True
    assert "Location" not in second.headers
    job_count = session.scalar(select(func.count()).select_from(ProcessingJob))
    assert job_count == 1


def test_a03_same_content_in_another_profile_is_not_a_duplicate(client: TestClient) -> None:
    first = upload(client, INVOICE_TXT, profile="invoice")
    second = upload(client, INVOICE_TXT, profile="customer_message")
    assert second.status_code == 202
    assert second.json()["id"] != first.json()["id"]


def test_a03_duplicate_message(client: TestClient) -> None:
    first = message(client)
    second = message(client)
    assert (second.status_code, second.json()["id"]) == (200, first.json()["id"])


# --------------------------------------------------------------------- A-04


@pytest.mark.parametrize(
    ("content", "filename", "profile", "status", "code"),
    [
        (b"", "empty.txt", "invoice", 400, "EMPTY_FILE"),
        (b"a" * (MAX_UPLOAD_BYTES + 1), "big.txt", "invoice", 413, "FILE_TOO_LARGE"),
        (b"MZ\x90\x00\x03\x00binary", "notes.txt", "invoice", 415, "UNSUPPORTED_FILE_TYPE"),
        (b"\xff\xfe not utf-8", "notes.txt", "invoice", 415, "UNSUPPORTED_FILE_TYPE"),
        (b"just text pretending", "fake.pdf", "invoice", 202, None),  # text is accepted
        (PDF, "message.pdf", "customer_message", 415, "UNSUPPORTED_FILE_TYPE"),
    ],
)
def test_a04_file_checks(
    client: TestClient,
    storage_dir: Path,
    content: bytes,
    filename: str,
    profile: str,
    status: int,
    code: str | None,
) -> None:
    response = upload(client, content, filename=filename, profile=profile)
    if code is None:
        assert response.status_code == status
        # Detected by content: a ".pdf" name with text inside is stored as text.
        assert response.json()["mime_type"] == "text/plain"
        return
    assert_problem(response, status, code)
    assert stored_files(storage_dir) == []


def test_a04_body_over_the_limit_is_cut_by_the_middleware(client: TestClient) -> None:
    oversized = b"a" * (MAX_UPLOAD_BYTES + MULTIPART_OVERHEAD_BYTES + 1)
    assert_problem(upload(client, oversized), 413, "FILE_TOO_LARGE")


def test_a04_message_body_over_the_limit(client: TestClient) -> None:
    assert_problem(message(client, body="x" * (MAX_UPLOAD_BYTES + 1)), 413, "FILE_TOO_LARGE")


def test_a04_unknown_profile(client: TestClient) -> None:
    assert_problem(upload(client, INVOICE_TXT, profile="receipt"), 422, "VALIDATION_ERROR")


# --------------------------------------------------------------------- A-05


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "wrong-key"}])
def test_a05_api_key_is_required(app: FastAPI, headers: dict[str, str]) -> None:
    with TestClient(app) as anonymous:
        responses = [
            anonymous.get("/api/v1/documents", headers=headers),
            anonymous.get("/api/v1/profiles", headers=headers),
            anonymous.post("/api/v1/messages", json={}, headers=headers),
        ]
    bodies = []
    for response in responses:
        body = assert_problem(response, 401, "UNAUTHORIZED")
        assert response.headers["WWW-Authenticate"] == "ApiKey"
        bodies.append(body["detail"])
    assert len(set(bodies)) == 1  # same message whether missing or wrong


def test_a05_health_needs_no_api_key(app: FastAPI) -> None:
    with TestClient(app) as anonymous:
        response = anonymous.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


# --------------------------------------------------------------------- A-06


def test_a06_unexpected_error_hides_internals(app: FastAPI) -> None:
    def boom() -> None:
        raise RuntimeError("secret internal detail: password=hunter2")

    app.add_api_route("/boom", boom)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        response = test_client.get("/boom")

    body = assert_problem(response, 500, "INTERNAL_ERROR")
    assert "hunter2" not in response.text
    assert "Traceback" not in response.text
    assert body["detail"] == "An unexpected error occurred."


# --------------------------------------------------------------------- A-07


def test_a07_validation_errors_do_not_echo_input(client: TestClient) -> None:
    secret_text = "IBAN ES9121000418450200051332"  # noqa: S105 - synthetic sample
    response = client.post(
        "/api/v1/messages",
        json={"sender": "", "body": secret_text, "unexpected": secret_text},
    )
    body = assert_problem(response, 422, "VALIDATION_ERROR")
    assert secret_text not in response.text
    fields = {error["field"] for error in body["errors"]}
    assert {"body.sender", "body.unexpected"} <= fields


# --------------------------------------------------------------------- A-08


def test_a08_filters_and_cursor_pagination(client: TestClient, session: Session) -> None:
    message_ids = [message(client, body=f"message {i}").json()["id"] for i in range(5)]
    invoice_id = upload(client, INVOICE_TXT).json()["id"]
    session.execute(
        text("UPDATE documents SET status = 'failed' WHERE id = :id"), {"id": message_ids[0]}
    )

    seen: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 2, "profile": "customer_message"}
        if cursor:
            params["cursor"] = cursor
        page = client.get("/api/v1/documents", params=params).json()
        seen += [item["id"] for item in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert seen == list(reversed(message_ids))  # newest first, no repeats, none missing
    assert invoice_id not in seen

    failed = client.get("/api/v1/documents", params={"status": "failed"}).json()
    assert [item["id"] for item in failed["items"]] == [message_ids[0]]
    assert failed["next_cursor"] is None


def test_a08_document_detail_and_not_found(client: TestClient) -> None:
    created = message(client).json()
    detail = client.get(f"/api/v1/documents/{created['id']}")
    assert detail.status_code == 200
    assert detail.json()["current_result"] is None
    assert detail.json()["last_error"] is None

    assert_problem(client.get(f"/api/v1/documents/{uuid.uuid4()}"), 404, "NOT_FOUND")
    assert_problem(client.get("/api/v1/documents/not-a-uuid"), 422, "VALIDATION_ERROR")
    assert_problem(client.get("/api/v1/documents", params={"limit": 101}), 422, "VALIDATION_ERROR")


# --------------------------------------------------------------------- A-09


def test_a09_reprocess(client: TestClient, session: Session) -> None:
    document_id = message(client).json()["id"]

    assert_problem(client.post(f"/api/v1/documents/{document_id}/reprocess"), 409, "CONFLICT")

    session.execute(
        text("UPDATE processing_jobs SET status = 'failed' WHERE document_id = :id"),
        {"id": document_id},
    )
    session.execute(
        text("UPDATE documents SET status = 'failed' WHERE id = :id"), {"id": document_id}
    )
    response = client.post(f"/api/v1/documents/{document_id}/reprocess")

    assert response.status_code == 202, response.text
    assert response.json()["status"] == "queued"
    assert response.headers["Location"] == f"/api/v1/documents/{document_id}"
    statuses = session.scalars(
        select(ProcessingJob.status).where(ProcessingJob.document_id == uuid.UUID(document_id))
    ).all()
    assert sorted(statuses) == ["failed", "queued"]

    assert_problem(client.post(f"/api/v1/documents/{uuid.uuid4()}/reprocess"), 404, "NOT_FOUND")


# --------------------------------------------------------------------- A-10


def test_a10_failed_transaction_removes_the_stored_file(
    app: FastAPI, session: Session, storage_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object, **__: object) -> None:
        raise RuntimeError("database write failed")

    monkeypatch.setattr(repositories, "add_document_with_job", fail)
    with TestClient(app, raise_server_exceptions=False, headers=_auth()) as test_client:
        response = upload(test_client, INVOICE_TXT)

    assert_problem(response, 500, "INTERNAL_ERROR")
    assert stored_files(storage_dir) == []
    assert session.scalar(select(func.count()).select_from(Document)) == 0


# --------------------------------------------------------------------- A-11


def test_a11_request_id(client: TestClient) -> None:
    given = str(uuid.uuid4())
    assert client.get("/health", headers={"X-Request-ID": given}).headers["X-Request-ID"] == given

    injected = client.get("/health", headers={"X-Request-ID": "x\nFAKE LOG LINE"})
    returned = injected.headers["X-Request-ID"]
    assert returned != "x\nFAKE LOG LINE"
    assert uuid.UUID(returned)


# --------------------------------------------------------------------- A-12


def test_a12_filename_is_sanitized(client: TestClient, session: Session, storage_dir: Path) -> None:
    # Control characters are covered by the unit tests: the HTTP client
    # percent-encodes them before they reach the server.
    response = upload(client, INVOICE_TXT, filename="../../etc/passwd.txt")

    assert response.status_code == 202
    assert response.json()["original_filename"] == "passwd.txt"
    document = session.get(Document, uuid.UUID(response.json()["id"]))
    assert document is not None and document.storage_path is not None
    assert ".." not in document.storage_path
    assert (storage_dir / document.storage_path).resolve().is_relative_to(storage_dir.resolve())


# --------------------------------------------------------------------- A-13


def test_a13_health_reports_database_down(settings: Settings, storage_dir: Path) -> None:
    unreachable = create_engine(
        "postgresql+psycopg://app@127.0.0.1:1/none", connect_args={"connect_timeout": 2}
    )
    app = create_app(settings, engine=unreachable)
    with TestClient(app) as test_client:
        response = test_client.get("/health")
    unreachable.dispose()

    body = assert_problem(response, 503, "SERVICE_UNAVAILABLE")
    assert "127.0.0.1" not in response.text
    assert body["detail"] == "The database is not reachable."


def _auth() -> dict[str, str]:
    from tests.api.conftest import API_KEY

    return {"X-API-Key": API_KEY}


def test_profiles_are_listed(client: TestClient) -> None:
    response = client.get("/api/v1/profiles")
    assert response.status_code == 200
    by_name = {profile["name"]: profile for profile in response.json()}
    assert set(by_name) == {"invoice", "customer_message"}
    assert by_name["invoice"]["accepted_mime_types"] == ["application/pdf", "text/plain"]


def test_a03_concurrent_duplicate_resolves_to_existing_document(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulates the race: the pre-check misses, the unique constraint catches it."""
    first = upload(client, INVOICE_TXT)
    real_find = repositories.find_by_content
    calls = {"n": 0}

    def miss_first_lookup(*args: Any, **kwargs: Any) -> Document | None:
        calls["n"] += 1
        return None if calls["n"] == 1 else real_find(*args, **kwargs)

    monkeypatch.setattr(repositories, "find_by_content", miss_first_lookup)
    second = upload(client, INVOICE_TXT)

    assert (second.status_code, second.json()["id"]) == (200, first.json()["id"])
    assert second.json()["duplicate"] is True
