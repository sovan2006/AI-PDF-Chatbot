from typing import Literal

from pydantic import BaseModel

ComponentState = Literal["ready", "disabled", "unavailable"]


class HealthResponse(BaseModel):
    status: Literal["healthy"] = "healthy"
    service: str
    version: str


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"] = "ready"
    checks: dict[str, bool]


class ReadinessDetailsResponse(BaseModel):
    status: Literal["ready", "not_ready"] = "ready"
    application_ready: bool
    components: dict[str, ComponentState]
