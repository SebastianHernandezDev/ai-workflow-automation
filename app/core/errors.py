"""Domain exceptions with a stable ``code`` and a message that is safe to show.

Services raise these; ``app.api.errors`` maps each class to an HTTP status.
The message must never contain document content, credentials or internals.
"""


class AppError(Exception):
    code = "APP_ERROR"
    title = "Application error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFoundError(AppError):
    code = "NOT_FOUND"
    title = "Not found"


class ConflictError(AppError):
    code = "CONFLICT"
    title = "Conflict"


class AuthenticationError(AppError):
    code = "UNAUTHORIZED"
    title = "Unauthorized"


class EmptyFileError(AppError):
    code = "EMPTY_FILE"
    title = "Empty file"


class FileTooLargeError(AppError):
    code = "FILE_TOO_LARGE"
    title = "File too large"


class UnsupportedFileTypeError(AppError):
    code = "UNSUPPORTED_FILE_TYPE"
    title = "Unsupported file type"


class ServiceUnavailableError(AppError):
    code = "SERVICE_UNAVAILABLE"
    title = "Service unavailable"
