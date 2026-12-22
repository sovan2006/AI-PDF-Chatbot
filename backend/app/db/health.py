from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError


def database_is_ready(engine: Engine) -> bool:
    try:
        with engine.connect() as connection:
            result = connection.execute(text("SELECT 1")).scalar_one()

            return result == 1

    except SQLAlchemyError:
        return False
