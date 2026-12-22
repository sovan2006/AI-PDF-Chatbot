from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.schemas.workspace import WorkspaceRole


class MembershipUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["admin", "member", "viewer"]


class MembershipResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    workspace_id: UUID
    user_id: UUID
    role: WorkspaceRole
    created_at: datetime


class MembershipListResponse(BaseModel):
    items: list[MembershipResponse]
    limit: int
    offset: int
    has_more: bool
