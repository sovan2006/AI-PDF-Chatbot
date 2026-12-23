from pathlib import Path

from app.embeddings.engine import (
    EmbeddingEngine,
    EmbeddingEngineError,
)
from app.embeddings.profile import EMBEDDING_PROFILE
from app.embeddings.settings import EmbeddingSettings


def load_embedding_engine(
    settings: EmbeddingSettings | None = None,
) -> EmbeddingEngine:
    settings = settings or EmbeddingSettings()

    if not settings.enabled:
        raise EmbeddingEngineError("EMBEDDING_DISABLED")

    try:
        import torch
        from huggingface_hub import snapshot_download
        from transformers import AutoModel, AutoTokenizer
    except ImportError:
        raise EmbeddingEngineError("EMBEDDING_RUNTIME_UNAVAILABLE") from None

    profile = EMBEDDING_PROFILE

    try:
        path = snapshot_download(
            repo_id=profile.model_id,
            revision=profile.model_revision,
            cache_dir=str(settings.cache_dir),
            local_files_only=True,
            token=False,
        )

        if Path(path).name != profile.model_revision:
            raise EmbeddingEngineError("MODEL_REVISION_MISMATCH")

        tokenizer = AutoTokenizer.from_pretrained(
            path,
            local_files_only=True,
            trust_remote_code=False,
            use_fast=True,
        )

        torch.set_num_threads(settings.cpu_threads)

        model = (
            AutoModel.from_pretrained(
                path,
                local_files_only=True,
                trust_remote_code=False,
                use_safetensors=True,
            )
            .to("cpu")
            .float()
            .eval()
        )

    except EmbeddingEngineError:
        raise
    except Exception:
        raise EmbeddingEngineError("EMBEDDING_MODEL_LOAD_FAILED") from None

    if not tokenizer.is_fast or model.config.hidden_size != profile.dimensions:
        raise EmbeddingEngineError("EMBEDDING_MODEL_CONFIGURATION_MISMATCH")

    def encode_batch(
        texts: tuple[str, ...],
        expected_counts: tuple[int, ...],
    ):
        inputs = tokenizer(
            list(texts),
            add_special_tokens=True,
            padding=True,
            truncation=False,
            return_tensors="pt",
            verbose=False,
        )

        actual_counts = tuple(inputs["attention_mask"].sum(dim=1).tolist())

        if actual_counts != expected_counts:
            raise EmbeddingEngineError("EMBEDDING_TOKEN_COUNT_MISMATCH")

        if inputs["input_ids"].shape[1] > profile.max_tokens:
            raise EmbeddingEngineError("EMBEDDING_TOKEN_LIMIT_EXCEEDED")

        with torch.inference_mode():
            outputs = model(**inputs)

            mask = inputs["attention_mask"].unsqueeze(-1)

            hidden = outputs.last_hidden_state.masked_fill(
                ~mask.bool(),
                0.0,
            )

            pooled = hidden.sum(dim=1) / mask.sum(dim=1)

            vectors = torch.nn.functional.normalize(
                pooled,
                p=2,
                dim=1,
            )

        return vectors.cpu().tolist()

    return EmbeddingEngine(
        tokenizer=tokenizer,
        encoder=encode_batch,
        profile=profile,
        batch_size=settings.batch_size,
        max_batch_tokens=settings.max_batch_tokens,
        max_segments_per_chunk=settings.max_segments_per_chunk,
    )
