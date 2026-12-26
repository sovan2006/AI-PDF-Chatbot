import pytest

from app.generation.language import (
    dominant_script,
    evidence_matches_answer_script,
)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("DocuMind uses PostgreSQL.", "LATIN"),
        ("ডকুমেন্ট ৩০ দিনের জন্য সংরক্ষণ করা হয়।", "BENGALI"),
        ("दस्तावेज 30 दिनों तक सुरक्षित रहते हैं।", "DEVANAGARI"),
        ("", None),
        ("12345", None),
        ("   ", None),
        ("中文文本", None),
        ("aअ", None),
        (None, None),
    ],
)
def test_dominant_script(text, expected):
    assert dominant_script(text) == expected


@pytest.mark.parametrize(
    "evidence,language,question,expected",
    [
        ("DocuMind uses PostgreSQL.", "en", "", True),
        ("DocuMind uses PostgreSQL.", "bn", "", False),
        ("DocuMind uses PostgreSQL.", "hi", "", False),
        ("বাংলা ভাষা ব্যবহার করা হয়।", "bn", "", True),
        ("हिंदी भाषा का उपयोग होता है।", "hi", "", True),
        ("বাংলা ভাষা ব্যবহার করা হয়।", "en", "", False),
        (
            "ডকুমেন্ট সংরক্ষণ করা হয়।",
            "auto",
            "ডকুমেন্ট কোথায় সংরক্ষণ করা হয়?",
            True,
        ),
        (
            "Documents are stored.",
            "auto",
            "ডকুমেন্ট কোথায় সংরক্ষণ করা হয়?",
            False,
        ),
        ("Documents are stored.", "auto", "12345", False),
        ("Documents are stored.", "unknown", "", False),
        ("Documents are stored.", None, "", False),
    ],
)
def test_language_gate(evidence, language, question, expected):
    assert (
        evidence_matches_answer_script(
            evidence,
            language,
            question=question,
        )
        is expected
    )
