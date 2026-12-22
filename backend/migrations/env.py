from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from app.db.models import Base
from app.db.settings import DatabaseSettings

target_metadata = Base.metadata

settings = DatabaseSettings()

if settings.migration_database_url is None:
    raise RuntimeError("Migration database URL is not configured.")

database_url = settings.migration_database_url.get_secret_value()


def include_name(name, type_, parent_names):
    if type_ == "schema":
        return name == "documind"
    return True


def run_migrations_offline():
    context.configure(
        url=database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        include_schemas=True,
        include_name=include_name,
        version_table_schema="documind_migrations",
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    engine = create_engine(
        database_url,
        poolclass=NullPool,
        hide_parameters=True,
    )

    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                include_schemas=True,
                include_name=include_name,
                version_table_schema="documind_migrations",
                compare_type=True,
            )

            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
