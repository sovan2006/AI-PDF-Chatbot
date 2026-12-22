from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session


def get_db_session(request: Request) -> Iterator[Session]:
    factory = request.app.state.session_factory

    with factory() as session:
        yield session


DatabaseSession = Annotated[
    Session,
    Depends(get_db_session),
]
