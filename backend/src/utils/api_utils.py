"""Error handling helpers for FastAPI endpoints."""

import logging
from functools import wraps
from typing import Any, Callable, TypeVar

from fastapi import HTTPException

logger = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable[..., Any])


class ServiceError(Exception):
    """Domain error mapped to an HTTP status code by ``handle_api_errors``."""

    def __init__(self, message: str, status_code: int = 503) -> None:
        self.message = message
        self.status_code = status_code
        super().__init__(message)


def ensure_service(service: Any, service_name: str) -> None:
    """Raise ``ServiceError(503)`` if ``service`` is unavailable."""
    if service is None:
        raise ServiceError(f"{service_name} service not available", status_code=503)


def handle_api_errors(func: F) -> F:
    """Convert ``ServiceError`` and unexpected exceptions into HTTP responses."""

    @wraps(func)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return await func(*args, **kwargs)
        except HTTPException:
            raise
        except ServiceError as exc:
            logger.error("Service error in %s: %s", func.__name__, exc.message)
            raise HTTPException(status_code=exc.status_code, detail=exc.message)
        except Exception as exc:
            logger.error("Unexpected error in %s: %s", func.__name__, exc, exc_info=True)
            raise HTTPException(status_code=500, detail="An unexpected error occurred")

    return wrapper  # type: ignore[return-value]
