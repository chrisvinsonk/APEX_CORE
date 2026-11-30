"""Simple token authentication and role authorization (OPS-002).

This is a local/development-capable boundary, not a hosted identity provider.
Credentials are configured through environment settings and never logged.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from apex.platform.api.errors import ApiError, ErrorCode, ErrorEnvelope
from apex.platform.config import Settings
from apex.platform.logging import get_correlation_id

AUTH_HEADER = "Authorization"
BEARER_PREFIX = "Bearer "


class Role(StrEnum):
    VIEWER = "viewer"
    EDITOR = "editor"
    ADMIN = "admin"


ROLE_ORDER = {Role.VIEWER: 1, Role.EDITOR: 2, Role.ADMIN: 3}


@dataclass(frozen=True, slots=True)
class AuthContext:
    subject: str
    role: Role


class AuthMiddleware(BaseHTTPMiddleware):
    """Authenticate mutating/privileged requests when auth is enabled."""

    def __init__(self, app, settings: Settings) -> None:  # type: ignore[no-untyped-def]
        super().__init__(app)
        self.settings = settings

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        try:
            if not self.settings.auth_enabled:
                request.state.auth = AuthContext(subject="anonymous", role=Role.ADMIN)
                return await call_next(request)

            path = request.url.path
            public_paths = {
                "/health/live",
                "/health/ready",
                "/openapi.json",
                "/docs",
                "/docs/oauth2-redirect",
            }
            if path in public_paths:
                request.state.auth = AuthContext(subject="public", role=Role.VIEWER)
                return await call_next(request)

            is_mutation = request.method in {"POST", "PUT", "PATCH", "DELETE"}
            header = request.headers.get(AUTH_HEADER)
            if header and header.startswith(BEARER_PREFIX):
                token = header.removeprefix(BEARER_PREFIX).strip()
                expected = self.settings.auth_api_token.get_secret_value()
                if not token or token != expected:
                    raise ApiError(ErrorCode.UNAUTHORIZED, "invalid credentials", 401, {})
                role = Role(self.settings.auth_role)
                request.state.auth = AuthContext(subject="configured-token", role=role)
            else:
                # Unauthenticated reads are allowed as viewer; mutations require auth.
                request.state.auth = AuthContext(subject="anonymous", role=Role.VIEWER)
                if is_mutation:
                    raise ApiError(
                        ErrorCode.UNAUTHORIZED,
                        "authentication required",
                        401,
                        {"header": AUTH_HEADER},
                    )

            if is_mutation and ROLE_ORDER[request.state.auth.role] < ROLE_ORDER[Role.EDITOR]:
                raise ApiError(
                    ErrorCode.FORBIDDEN, "insufficient role for mutation", 403, {}
                )
            return await call_next(request)
        except ApiError as exc:
            request_id = (
                get_correlation_id() or request.headers.get("X-Correlation-ID") or "unknown"
            )
            envelope = ErrorEnvelope(
                code=exc.code,
                message=exc.message,
                details=exc.details,
                request_id=request_id,
            )
            return JSONResponse(
                status_code=exc.status_code, content=envelope.model_dump(mode="json")
            )
