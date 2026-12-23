import hashlib
import os
from dataclasses import replace

import pytest

from app.embeddings.profile import EMBEDDING_PROFILE
from app.embeddings.segmentation import plan_segments
from app.embeddings.settings import EmbeddingSettings


class CharacterTokenizer:
    is_fast = True

    def __call__(
        self,
        text,
        *,
        add_special_tokens,
        truncation,
        return_offsets_mapping,
        verbose,
    ):
        assert add_special_tokens is True
        assert truncation is False
        assert return_offsets_mapping is True

        offsets = [(0, 0)] + [(i, i + 1) for i in range(len(text))] + [(0, 0)]

        return {
            "input_ids": [1] * len(offsets),
            "offset_mapping": offsets,
        }


class RepeatedOffsetTokenizer(CharacterTokenizer):
    def __call__(self, text, **kwargs):
        result = super().__call__(text, **kwargs)

        offsets = [(0, 0)]

        for offset in result["offset_mapping"][1:-1]:
            offsets.extend([offset, offset])

        offsets.append((0, 0))

        return {
            "input_ids": [1] * len(offsets),
            "offset_mapping": offsets,
        }


SMALL_PROFILE = replace(
    EMBEDDING_PROFILE,
    segment_token_budget=20,
    segment_overlap_tokens=3,
)


def assert_segments(source, segments, profile):
    assert segments

    covered = 0
    reconstructed = ""

    for index, segment in enumerate(segments, 1):
        assert segment.segment_index == index

        assert segment.start_char <= covered
        assert segment.end_char > covered

        assert segment.text == source[segment.start_char : segment.end_char]

        assert (
            segment.sha256 == hashlib.sha256(segment.text.encode("utf-8")).hexdigest()
        )

        assert 0 < segment.token_count <= (profile.segment_token_budget)

        reconstructed += segment.text[covered - segment.start_char :]

        covered = segment.end_char

    assert covered == len(source)
    assert reconstructed == source


def test_short_text():
    source = "DocuMind AI বাংলা हिंदी"

    segments = plan_segments(
        source,
        CharacterTokenizer(),
    )

    assert len(segments) == 1

    assert_segments(
        source,
        segments,
        EMBEDDING_PROFILE,
    )


def test_long_text_with_overlap():
    source = "abcdefghijklmnopqrstuvwxyz" * 5

    segments = plan_segments(
        source,
        CharacterTokenizer(),
        SMALL_PROFILE,
    )

    assert len(segments) > 1

    assert any(
        following.start_char < previous.end_char
        for previous, following in zip(
            segments,
            segments[1:],
        )
    )

    assert_segments(
        source,
        segments,
        SMALL_PROFILE,
    )


def test_deterministic_segmentation():
    source = "বাংলা हिंदी English " * 10

    first = plan_segments(
        source,
        CharacterTokenizer(),
        SMALL_PROFILE,
    )

    second = plan_segments(
        source,
        CharacterTokenizer(),
        SMALL_PROFILE,
    )

    assert first == second


def test_repeated_unicode_offsets():
    source = "বাংলা हिंदी English " * 10

    profile = replace(
        EMBEDDING_PROFILE,
        segment_token_budget=35,
        segment_overlap_tokens=6,
    )

    segments = plan_segments(
        source,
        RepeatedOffsetTokenizer(),
        profile,
    )

    assert_segments(source, segments, profile)


def test_no_overlap():
    source = "abcdefghijklmnopqrstuvwxyz" * 4

    profile = replace(
        SMALL_PROFILE,
        segment_overlap_tokens=0,
    )

    segments = plan_segments(
        source,
        CharacterTokenizer(),
        profile,
    )

    for previous, following in zip(
        segments,
        segments[1:],
    ):
        assert previous.end_char == following.start_char

    assert_segments(source, segments, profile)


@pytest.mark.parametrize(
    "source",
    [
        "",
        "   ",
        chr(0),
        "a" * 4001,
        chr(0xD800),
        None,
    ],
)
def test_invalid_chunk_text(source):
    with pytest.raises(
        ValueError,
        match="INVALID_CHUNK_TEXT",
    ):
        plan_segments(source, CharacterTokenizer())


def test_slow_tokenizer_rejected():
    tokenizer = CharacterTokenizer()
    tokenizer.is_fast = False

    with pytest.raises(
        ValueError,
        match="FAST_TOKENIZER_REQUIRED",
    ):
        plan_segments("Example", tokenizer)


@pytest.mark.parametrize(
    "changes",
    [
        {"segment_token_budget": 513},
        {"segment_overlap_tokens": 448},
        {"segment_overlap_tokens": -1},
    ],
)
def test_invalid_policy(changes):
    profile = replace(
        EMBEDDING_PROFILE,
        **changes,
    )

    with pytest.raises(
        ValueError,
        match="INVALID_SEGMENT_POLICY",
    ):
        plan_segments(
            "Example",
            CharacterTokenizer(),
            profile,
        )


def test_impossible_token_budget():
    profile = replace(
        EMBEDDING_PROFILE,
        segment_token_budget=4,
        segment_overlap_tokens=0,
    )

    with pytest.raises(
        ValueError,
        match="TOKEN_BUDGET_TOO_SMALL",
    ):
        plan_segments(
            "Example",
            CharacterTokenizer(),
            profile,
        )


@pytest.fixture(scope="module")
def real_tokenizer():
    from huggingface_hub import snapshot_download
    from transformers import AutoTokenizer

    settings = EmbeddingSettings()

    path = snapshot_download(
        repo_id=EMBEDDING_PROFILE.model_id,
        revision=EMBEDDING_PROFILE.model_revision,
        cache_dir=str(settings.cache_dir),
        local_files_only=True,
        token=False,
    )

    return AutoTokenizer.from_pretrained(
        path,
        local_files_only=True,
        trust_remote_code=False,
        use_fast=True,
    )


@pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_EMBEDDING_TESTS") != "1",
    reason="Real tokenizer tests require explicit opt-in.",
)
@pytest.mark.parametrize(
    "source",
    [
        ("Artificial intelligence and machine learning support document retrieval. ")
        * 60,
        ("কৃত্রিম বুদ্ধিমত্তা নথি বিশ্লেষণ করতে সাহায্য করে। ") * 70,
        ("कृत्रिम बुद्धिमत्ता दस्तावेज़ विश्लेषण में मदद करती है। ") * 70,
    ],
)
def test_real_multilingual_tokenizer(
    real_tokenizer,
    source,
):
    source = source[:4000]

    segments = plan_segments(
        source,
        real_tokenizer,
    )

    assert len(segments) > 1

    assert_segments(
        source,
        segments,
        EMBEDDING_PROFILE,
    )

    for segment in segments:
        encoded = real_tokenizer(
            EMBEDDING_PROFILE.passage_prefix + segment.text,
            truncation=False,
            add_special_tokens=True,
        )

        assert len(encoded["input_ids"]) == segment.token_count
        assert segment.token_count <= 448


def test_literal_escape_sequences_preserved():
    source = "Literal " + chr(92) + "x00 and " + chr(92) + "ud800"

    segments = plan_segments(
        source,
        CharacterTokenizer(),
    )

    assert_segments(
        source,
        segments,
        EMBEDDING_PROFILE,
    )


def test_embedded_null_character_rejected():
    source = "Before" + chr(0) + "After"

    with pytest.raises(
        ValueError,
        match="INVALID_CHUNK_TEXT",
    ):
        plan_segments(source, CharacterTokenizer())


@pytest.mark.parametrize(
    "codepoint",
    [0xD800, 0xDBFF, 0xDC00, 0xDFFF],
)
def test_embedded_surrogate_rejected(codepoint):
    source = "Before" + chr(codepoint) + "After"

    with pytest.raises(
        ValueError,
        match="INVALID_CHUNK_TEXT",
    ):
        plan_segments(source, CharacterTokenizer())


def test_malformed_tokenizer_output():
    class InvalidTokenizer(CharacterTokenizer):
        def __call__(self, text, **kwargs):
            return {
                "input_ids": [1, 2],
                "offset_mapping": [(0, 0)],
            }

    with pytest.raises(
        ValueError,
        match="INVALID_TOKENIZER_OUTPUT",
    ):
        plan_segments("Example", InvalidTokenizer())


def test_invalid_tokenizer_offsets():
    class InvalidTokenizer(CharacterTokenizer):
        def __call__(self, text, **kwargs):
            return {
                "input_ids": [1],
                "offset_mapping": [
                    (0, len(text) + 1),
                ],
            }

    with pytest.raises(
        ValueError,
        match="INVALID_TOKENIZER_OFFSETS",
    ):
        plan_segments("Example", InvalidTokenizer())


def test_overlap_larger_than_body():
    profile = replace(
        SMALL_PROFILE,
        segment_overlap_tokens=15,
    )

    source = "abcdefghijklmnopqrstuvwxyz" * 4

    segments = plan_segments(
        source,
        CharacterTokenizer(),
        profile,
    )

    assert_segments(source, segments, profile)


def test_repeated_offsets_prevent_overlap():
    profile = replace(
        EMBEDDING_PROFILE,
        segment_token_budget=26,
        segment_overlap_tokens=5,
    )

    source = "abcdefghijklmnopqrstuvwxyz"

    segments = plan_segments(
        source,
        RepeatedOffsetTokenizer(),
        profile,
    )

    assert_segments(source, segments, profile)
