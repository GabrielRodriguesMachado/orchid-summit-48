import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError

from app import gate, graph, supervisor, tracing
from app.api import admin, chat, health, metrics, middleware, operator
from app.common import close_pool, configure_logging, get_logger, get_settings

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    settings = get_settings()
    tracing.setup()
    for key in ("OPENAI_API_KEY", "TAVILY_API_KEY"):
        if not os.getenv(key):
            raise ValueError(f"{key} is required")
    graph.setup()
    logger.info("application_started", extra={"supervisor_model": supervisor.model_name()})
    if not settings.metrics_token:
        logger.warning("metrics_token_missing")
    try:
        yield
    finally:
        graph.close()
        gate.close()
        tracing.close()
        close_pool()


app = FastAPI(lifespan=lifespan)
app.add_middleware(middleware.RequestMiddleware)
app.add_exception_handler(RequestValidationError, middleware.validation_error)
for module in (chat, health, operator, metrics, admin):
    app.include_router(module.router)
