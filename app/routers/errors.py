"""The contract's error body, `{"error": {"code", "message"}}` (docs/contract.md, Errors), for every router."""

from typing import cast

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


class ApiError(Exception):
    """An error answer; the message is shown to the caller, so it never holds a token or a credential."""

    def __init__(self, status: int, code: str, message: str, headers: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers


async def _api_error_response(_request: Request, error: Exception) -> JSONResponse:
    api_error = cast(ApiError, error)  # registered for ApiError only
    return JSONResponse(
        {"error": {"code": api_error.code, "message": api_error.message}},
        status_code=api_error.status,
        headers=api_error.headers,
    )


INVALID_REQUEST_MESSAGE = "A parameter is missing or malformed."


async def _invalid_request_response(_request: Request, _error: Exception) -> JSONResponse:
    return JSONResponse({"error": {"code": "invalid_request", "message": INVALID_REQUEST_MESSAGE}}, status_code=400)


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error_response)
    app.add_exception_handler(RequestValidationError, _invalid_request_response)
