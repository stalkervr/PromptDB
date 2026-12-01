"""Typed application errors mapped to HTTP responses by the web layer."""


class AppError(Exception):
    status = 500
    code = "internal_error"

    def __init__(self, message, *, status=None, code=None, headers=None):
        super().__init__(message)
        self.message = message
        if status is not None:
            self.status = status
        if code is not None:
            self.code = code
        self.headers = headers or {}


class BadRequest(AppError):
    status = 400
    code = "bad_request"


class ValidationError(AppError):
    status = 422
    code = "validation_error"


class Unauthorized(AppError):
    status = 401
    code = "unauthorized"

    def __init__(self, message="Authentication required", *, realm="PromptDB"):
        super().__init__(message, headers={"WWW-Authenticate": f'Basic realm="{realm}", charset="UTF-8"'})


class Forbidden(AppError):
    status = 403
    code = "forbidden"


class NotFound(AppError):
    status = 404
    code = "not_found"


class MethodNotAllowed(AppError):
    status = 405
    code = "method_not_allowed"


class Conflict(AppError):
    status = 409
    code = "conflict"


class SetupRequired(AppError):
    """Every route but the setup window, while the instance has no settings yet."""

    status = 409
    code = "setup_required"


class PayloadTooLarge(AppError):
    status = 413
    code = "payload_too_large"


class UnsupportedMediaType(AppError):
    status = 415
    code = "unsupported_media_type"
