"""Add GIN expression index for chunk full-text retrieval."""

import sqlalchemy as sa
from alembic import op

revision = "a64c0e19b72d"
down_revision = "e51b8c7d9a20"
branch_labels = None
depends_on = None

SCHEMA = "documind"
TABLE = "document_chunks"
INDEX = "ix_document_chunks_fts"


def upgrade() -> None:
    op.create_index(
        INDEX,
        TABLE,
        [sa.text("to_tsvector('simple'::regconfig, text)")],
        schema=SCHEMA,
        postgresql_using="gin",
    )


def downgrade() -> None:
    op.drop_index(
        INDEX,
        table_name=TABLE,
        schema=SCHEMA,
    )
