from typing import Literal

from pydantic import BaseModel


class AuthSessionResponse(BaseModel):
    status: Literal["authenticated"] = "authenticated"
    issuer: str
    subject: str
