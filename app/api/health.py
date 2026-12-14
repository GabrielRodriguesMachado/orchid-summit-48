from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.common import connection

router = APIRouter()


@router.get("/health")
def health() -> JSONResponse:
    try:
        with connection() as conn:
            conn.execute("SELECT 1")
    except Exception:
        return JSONResponse({"status": "unavailable", "checks": {"database": "error"}}, 503)
    return JSONResponse({"status": "ok", "checks": {"database": "ok"}})
