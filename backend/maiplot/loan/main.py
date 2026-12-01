"""Loan service FastAPI app."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from maiplot.core.telemetry import setup_telemetry
from maiplot.loan.routes.admin_loans import router as admin_loans_router
from maiplot.loan.routes.loans import router as loans_router
from maiplot.loan.routes.webhooks import router as webhooks_router
from maiplot.loan.security import AdminAccessError, AuthenticationError

_HTTP_422 = 422
_HTTP_401 = 401
_HTTP_403 = 403

SERVICE_NAME = "loan-service"

app = FastAPI(title="Maiplot Loan Service", version="0.1.0")
setup_telemetry(SERVICE_NAME, app)
app.include_router(loans_router)
app.include_router(admin_loans_router)
app.include_router(webhooks_router)


@app.exception_handler(RequestValidationError)
async def _validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=_HTTP_422,
        content={
            "error_code": "VALIDATION_ERROR",
            "message": "Request validation failed.",
            "details": {"errors": _safe_errors(exc)},
        },
    )


@app.exception_handler(AuthenticationError)
async def _auth_handler(request: Request, exc: AuthenticationError) -> JSONResponse:
    return JSONResponse(
        status_code=_HTTP_401,
        content={"error_code": exc.code, "message": exc.message, "details": {}},
    )


@app.exception_handler(AdminAccessError)
async def _admin_handler(request: Request, exc: AdminAccessError) -> JSONResponse:
    return JSONResponse(
        status_code=_HTTP_403,
        content={"error_code": exc.code, "message": exc.message, "details": {}},
    )


def _safe_errors(exc: RequestValidationError) -> list[dict[str, object]]:
    safe: list[dict[str, object]] = []
    for err in exc.errors():
        safe.append(
            {
                "loc": list(err.get("loc", ())),
                "msg": err.get("msg", ""),
                "type": err.get("type", ""),
            }
        )
    return safe


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": SERVICE_NAME}
