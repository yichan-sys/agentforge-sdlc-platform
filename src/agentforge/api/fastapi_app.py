"""Optional FastAPI ASGI entrypoint sharing the exact same APIController."""

from __future__ import annotations

from agentforge.api.handlers import APIController
from agentforge.config import Settings
from agentforge.pipeline.orchestrator import PipelineService

settings = Settings.from_env()
service = PipelineService(settings=settings, start_local_worker=settings.queue_backend == "local")
controller = APIController(service)
controller.seed_if_empty()

try:
    from fastapi import FastAPI, Request  # type: ignore
    from fastapi.responses import JSONResponse  # type: ignore
    from fastapi.staticfiles import StaticFiles  # type: ignore
except ImportError:
    app = None
else:
    app = FastAPI(title="AgentForge SDLC Platform", version="0.1.0")

    @app.api_route("/api/{rest_of_path:path}", methods=["GET", "POST"])
    async def dispatch_api(request: Request, rest_of_path: str) -> JSONResponse:
        body = await request.json() if request.method == "POST" else {}
        status, data = controller.handle(
            request.method,
            f"/api/{rest_of_path}",
            dict(request.query_params),
            body,
        )
        return JSONResponse(status_code=status, content=data)

    app.mount("/", StaticFiles(directory=str(settings.web_dir), html=True), name="web")
