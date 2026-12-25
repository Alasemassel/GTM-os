from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}


def host_name(header: str) -> str:
    if header.startswith("["):
        return header.split("]")[0] + "]"
    return header.split(":")[0].lower()


class LocalOnlyMiddleware(BaseHTTPMiddleware):
    """Refuse any request whose Host header is not this machine (blocks DNS rebinding)."""

    async def dispatch(self, request, call_next):
        if host_name(request.headers.get("host", "")) not in LOCAL_HOSTS:
            return JSONResponse({"detail": "Local requests only."}, status_code=403)
        return await call_next(request)
