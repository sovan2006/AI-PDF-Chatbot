"""Protect conversation answers when sources become unavailable."""

from alembic import op

revision = "f14b8c620ad3"
down_revision = "e03f9c425ab1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION documind.redact_document_answers()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog
        AS $$
        DECLARE
            reason_code text;
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                IF OLD.status <> 'stored'
                   OR NEW.status = 'stored' THEN
                    RETURN NEW;
                END IF;

                reason_code := 'SOURCE_UNAVAILABLE';
            ELSE
                reason_code := 'SOURCE_DELETED';
            END IF;

            WITH affected AS (
                UPDATE documind.conversation_turns AS t
                SET
                    status = 'redacted',
                    response_payload = NULL,
                    error_code = reason_code,
                    lease_token = NULL,
                    lease_expires_at = NULL
                WHERE t.workspace_id = OLD.workspace_id
                  AND t.status = 'answered'
                  AND EXISTS (
                      SELECT 1
                      FROM documind.conversation_turn_sources AS s
                      WHERE s.workspace_id = OLD.workspace_id
                        AND s.document_id = OLD.id
                        AND s.turn_id = t.id
                  )
                RETURNING t.id, t.workspace_id
            )
            DELETE FROM documind.conversation_turn_sources AS s
            USING affected AS a
            WHERE s.turn_id = a.id
              AND s.workspace_id = a.workspace_id;

            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;

            RETURN NEW;
        END;
        $$;
        """
    )

    op.execute(
        """
        CREATE TRIGGER trg_document_answer_redaction
        BEFORE DELETE OR UPDATE OF status
        ON documind.documents
        FOR EACH ROW
        EXECUTE FUNCTION documind.redact_document_answers();
        """
    )

    op.execute(
        """
        CREATE FUNCTION documind.guard_conversation_source()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog
        AS $$
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                RAISE EXCEPTION USING
                    ERRCODE = '23514',
                    MESSAGE = 'CONVERSATION_SOURCE_IMMUTABLE';
            END IF;

            PERFORM 1
            FROM documind.documents AS d
            WHERE d.id = NEW.document_id
              AND d.workspace_id = NEW.workspace_id
              AND d.status = 'stored'
            FOR SHARE;

            IF NOT FOUND THEN
                RAISE EXCEPTION USING
                    ERRCODE = '23514',
                    MESSAGE = 'CONVERSATION_SOURCE_UNAVAILABLE';
            END IF;

            PERFORM 1
            FROM documind.conversation_turns AS t
            WHERE t.id = NEW.turn_id
              AND t.workspace_id = NEW.workspace_id
              AND t.status = 'answered'
            FOR SHARE;

            IF NOT FOUND THEN
                RAISE EXCEPTION USING
                    ERRCODE = '23514',
                    MESSAGE = 'CONVERSATION_SOURCE_INVALID_TURN';
            END IF;

            RETURN NEW;
        END;
        $$;
        """
    )

    op.execute(
        """
        CREATE TRIGGER trg_guard_conversation_source
        BEFORE INSERT OR UPDATE
        ON documind.conversation_turn_sources
        FOR EACH ROW
        EXECUTE FUNCTION documind.guard_conversation_source();
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TRIGGER trg_guard_conversation_source
        ON documind.conversation_turn_sources;
        """
    )

    op.execute("DROP FUNCTION documind.guard_conversation_source();")

    op.execute(
        """
        DROP TRIGGER trg_document_answer_redaction
        ON documind.documents;
        """
    )

    op.execute("DROP FUNCTION documind.redact_document_answers();")
