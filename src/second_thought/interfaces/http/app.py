"""FastAPI app factory."""

from fastapi import FastAPI

from second_thought.bootstrap import HealthStatus, build_health_status


def create_app() -> FastAPI:
    status = build_health_status()
    app = FastAPI(title="Second Thought", version=status.version)

    @app.get("/healthz")
    def healthz() -> HealthStatus:
        return status

    return app
