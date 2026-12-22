from datetime import datetime
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator


class WorkspaceRole(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"
    VIEWER = "viewer"


class WorkspaceCreate(BaseModel):
    name: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=1,
            max_length=150,
        ),
    ]

    model_config = ConfigDict(extra="forbid")

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        if any(ord(character) < 32 or ord(character) == 127 for character in value):
            raise ValueError("Workspace name contains invalid characters.")

        return value


class WorkspaceResponse(BaseModel):
    id: UUID
    name: str
    created_at: datetime
    role: WorkspaceRole


class WorkspaceListResponse(BaseModel):
    items: list[WorkspaceResponse]
    limit: int
    offset: int
    has_more: bool


class WorkspaceRename(WorkspaceCreate):
    """Validated workspace rename request."""
