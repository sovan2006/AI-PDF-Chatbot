from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.retrieval.context import ContextSelection, select_context
from app.retrieval.dense import dense_search
from app.retrieval.fusion import HybridHit, fuse_results
from app.retrieval.query import (
    QueryEmbedder,
    QueryEmbedding,
    RetrievalUnavailableError,
)
from app.retrieval.settings import RetrievalSettings
from app.retrieval.sparse import sparse_search
from app.schemas.retrieval import RetrievalRequest
from app.security.jwt import AuthenticatedIdentity
from app.security.permissions import WorkspacePermission
from app.security.workspace_access import check_workspace_access
from app.services.users import find_user


@dataclass(frozen=True, slots=True)
class HybridSearchResult:
    profile_id: str
    dense_candidate_count: int
    sparse_candidate_count: int
    hits: tuple[HybridHit, ...]


@dataclass(frozen=True, slots=True)
class ContextSearchResult:
    retrieval: HybridSearchResult
    context: ContextSelection


def _validate_search(
    workspace_id: UUID,
    request: RetrievalRequest,
    settings: RetrievalSettings,
) -> None:
    if not settings.enabled:
        raise RetrievalUnavailableError("RETRIEVAL_DISABLED")

    if not isinstance(workspace_id, UUID):
        raise ValueError("INVALID_WORKSPACE_ID")

    if not isinstance(request, RetrievalRequest):
        raise ValueError("INVALID_RETRIEVAL_REQUEST")


def search_candidates(
    session: Session,
    workspace_id: UUID,
    request: RetrievalRequest,
    query_embedding: QueryEmbedding,
    settings: RetrievalSettings,
) -> HybridSearchResult:
    _validate_search(workspace_id, request, settings)

    dense = dense_search(
        session,
        workspace_id,
        query_embedding,
        limit=settings.dense_candidates,
        document_ids=request.document_ids,
    )

    sparse = sparse_search(
        session,
        workspace_id,
        request.query,
        limit=settings.sparse_candidates,
        match_mode=settings.sparse_match_mode,
        document_ids=request.document_ids,
    )

    top_k = request.top_k if request.top_k is not None else settings.default_top_k

    hits = fuse_results(
        dense,
        sparse,
        k=settings.rrf_k,
        limit=top_k,
    )

    return HybridSearchResult(
        profile_id=query_embedding.profile_id,
        dense_candidate_count=len(dense),
        sparse_candidate_count=len(sparse),
        hits=hits,
    )


class HybridRetriever:
    def __init__(
        self,
        factory: sessionmaker[Session],
        settings: RetrievalSettings | None = None,
        *,
        embedder: QueryEmbedder | None = None,
    ):
        self.factory = factory
        self.settings = settings or RetrievalSettings()
        self._embedder = embedder or QueryEmbedder(settings=self.settings)

    def search(
        self,
        workspace_id: UUID,
        request: RetrievalRequest,
    ) -> HybridSearchResult:
        return self._search(workspace_id, request)

    def search_authorized(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        request: RetrievalRequest,
    ) -> HybridSearchResult:
        if not isinstance(identity, AuthenticatedIdentity):
            raise ValueError("INVALID_AUTHENTICATED_IDENTITY")

        def authorize(session: Session) -> None:
            user = find_user(session, identity)

            if user is None:
                raise HTTPException(
                    status_code=404,
                    detail="User profile has not been provisioned.",
                )

            check_workspace_access(
                session,
                user.id,
                workspace_id,
                WorkspacePermission.READ_DOCUMENTS,
            )

        return self._search(
            workspace_id,
            request,
            authorize=authorize,
        )

    def _search(
        self,
        workspace_id: UUID,
        request: RetrievalRequest,
        *,
        authorize: Callable[[Session], None] | None = None,
    ) -> HybridSearchResult:
        _validate_search(
            workspace_id,
            request,
            self.settings,
        )

        if authorize is not None:
            try:
                with self.factory.begin() as session:
                    session.execute(text("SET TRANSACTION READ ONLY"))
                    session.execute(text("SET LOCAL statement_timeout = '5s'"))
                    authorize(session)

            except SQLAlchemyError:
                raise RetrievalUnavailableError(
                    "RETRIEVAL_DATABASE_UNAVAILABLE"
                ) from None

        # No database transaction is held during model inference.
        query_embedding = self._embedder.embed(request.query)

        try:
            with self.factory.begin() as session:
                session.execute(
                    text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                )

                session.execute(text("SET LOCAL statement_timeout = '5s'"))

                # Authorization and candidate selection use
                # the same read-only database snapshot.
                if authorize is not None:
                    authorize(session)

                return search_candidates(
                    session,
                    workspace_id,
                    request,
                    query_embedding,
                    self.settings,
                )

        except SQLAlchemyError:
            raise RetrievalUnavailableError("RETRIEVAL_DATABASE_UNAVAILABLE") from None

        except ValueError:
            raise RetrievalUnavailableError("RETRIEVAL_RANKING_FAILED") from None

    def search_with_context(
        self,
        workspace_id: UUID,
        request: RetrievalRequest,
    ) -> ContextSearchResult:
        result = self.search(workspace_id, request)
        return self._select_context(result)

    def search_authorized_with_context(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        request: RetrievalRequest,
    ) -> ContextSearchResult:
        result = self.search_authorized(
            identity,
            workspace_id,
            request,
        )

        return self._select_context(result)

    def _select_context(
        self,
        result: HybridSearchResult,
    ) -> ContextSearchResult:
        try:
            context = select_context(
                result.hits,
                self._embedder.count_context_tokens,
                max_tokens=self.settings.max_context_tokens,
            )

        except ValueError:
            raise RetrievalUnavailableError("RETRIEVAL_CONTEXT_FAILED") from None

        return ContextSearchResult(
            retrieval=result,
            context=context,
        )
