import unicodedata
from collections import Counter

SUPPORTED_SCRIPTS = {
    "en": "LATIN",
    "bn": "BENGALI",
    "hi": "DEVANAGARI",
}


def dominant_script(text: str) -> str | None:
    if not isinstance(text, str) or not text.strip():
        return None

    counts: Counter[str] = Counter()
    total = 0

    for char in text:
        if not char.isalpha():
            continue

        total += 1
        name = unicodedata.name(char, "")

        for script in SUPPORTED_SCRIPTS.values():
            if name.startswith(f"{script} "):
                counts[script] += 1
                break

    if total == 0 or not counts:
        return None

    script, count = counts.most_common(1)[0]

    if count * 2 <= total:
        return None

    return script


def evidence_matches_answer_script(
    evidence: str,
    answer_language: str,
    *,
    question: str = "",
) -> bool:
    if not isinstance(answer_language, str):
        return False

    if answer_language == "auto":
        expected = dominant_script(question)
    else:
        expected = SUPPORTED_SCRIPTS.get(answer_language)

    if expected is None:
        return False

    return dominant_script(evidence) == expected
