from __future__ import annotations

import asyncio
import json
import os
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.agent.engine import InvestigationEngine, encode_sse
from app.agent.model import create_model
from app.kubernetes_tools.client import KubernetesTools
from app.observability.tools import ObservabilityTools

app = FastAPI(title="Kubernetes Investigation Agent", version="0.1.0")
app.mount("/static", StaticFiles(directory="app/static"), name="static")


class InvestigationRequest(BaseModel):
    problem: str = Field(min_length=3, max_length=4000)
    backend: Literal["ollama", "cloudru"] | None = None


@app.get("/")
async def index():
    return FileResponse("app/static/index.html")


@app.get("/cluster")
async def cluster_page():
    return FileResponse("app/static/cluster.html")


@app.get("/api/health")
async def health():
    observability = ObservabilityTools()
    return {
        "status": "ok",
        "model": os.getenv("MODEL_BACKEND", "ollama"),
        "available_models": {
            "ollama": True,
            "cloudru": bool(os.getenv("CLOUDRU_API_KEY", "").strip()),
        },
        "kubernetes_mode": os.getenv("KUBERNETES_MODE", "kubeconfig"),
        "available_sources": {"kubernetes": True, **observability.configured},
    }


@app.get("/api/cluster")
def cluster_overview():
    try:
        return KubernetesTools().cluster_overview()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Не удалось загрузить состояние кластера: {exc}") from exc


@app.post("/api/investigate")
async def investigate(request: InvestigationRequest):
    problem = request.problem.strip()
    if not problem:
        raise HTTPException(status_code=422, detail="Описание проблемы не должно быть пустым.")

    try:
        model = create_model(request.backend)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    engine = InvestigationEngine(KubernetesTools(), model)

    async def stream():
        async for event in engine.investigate(problem):
            yield encode_sse(event)
            await asyncio.sleep(0)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
