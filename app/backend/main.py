"""Practice Desk FastAPI application."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import config, db
from .routers import (
    auth_routes,
    chat_routes,
    client_routes,
    documents,
    export_routes,
    firm_routes,
    search_routes,
)
from .services import ocr
from .services.worker import worker


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    worker.start()
    yield
    worker.stop()


app = FastAPI(
    title="Practice Desk API",
    version="1.0.0",
    description="Evidence-backed document intelligence for accounting practices.",
    lifespan=lifespan,
)

allowed_origins = os.getenv("PRACTICE_DESK_CORS_ORIGINS", "*")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in allowed_origins.split(",") if origin.strip()] or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_routes.router)
app.include_router(firm_routes.router)
app.include_router(client_routes.router)
app.include_router(documents.router)
app.include_router(search_routes.router)
app.include_router(chat_routes.router)
app.include_router(export_routes.router)


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "database": str(config.DATABASE_PATH),
        "data_dir": str(config.DATA_DIR),
        "ocr_available": ocr.tesseract_available(),
        "queue_depth": worker.queue.qsize(),
        "worker_idle": worker.is_idle(),
    }
