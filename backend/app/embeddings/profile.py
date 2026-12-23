import hashlib
import json
from dataclasses import asdict, dataclass


@dataclass(frozen=True, slots=True)
class EmbeddingProfileSpec:
    model_id: str = "intfloat/multilingual-e5-small"

    model_revision: str = "614241f622f53c4eeff9890bdc4f31cfecc418b3"

    pipeline_version: int = 1

    dimensions: int = 384
    max_tokens: int = 512

    segment_token_budget: int = 448
    segment_overlap_tokens: int = 32

    query_prefix: str = "query: "
    passage_prefix: str = "passage: "

    pooling: str = "masked_mean"
    segmentation: str = "fast_token_offsets_v1"
    normalize: bool = True

    @property
    def profile_id(self) -> str:
        payload = json.dumps(
            asdict(self),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        )

        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def database_values(self) -> dict[str, str | int]:
        return {
            "profile_id": self.profile_id,
            "model_id": self.model_id,
            "model_revision": self.model_revision,
            "pipeline_version": self.pipeline_version,
            "dimensions": self.dimensions,
            "max_tokens": self.max_tokens,
        }


EMBEDDING_PROFILE = EmbeddingProfileSpec()
