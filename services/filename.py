"""Shared PDF filename validation used across API and service layers."""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

_WINDOWS_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
)
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_UNSAFE_FILENAME_CHARS_RE = re.compile(r'[<>:"|?*]')


def _unquote_bounded(value: str, rounds: int = 3) -> str:
    decoded = value
    for _ in range(rounds):
        nxt = unquote(decoded)
        if nxt == decoded:
            break
        decoded = nxt
    return decoded


def validate_filename(raw_name: str | None) -> str | None:
    """Validate a PDF filename and return a safe basename, or None if invalid.

    Rejects control characters (including URL-encoded variants), HTML/Windows-unsafe
    punctuation (``< > : " | ? *``), path-only names (``.``, ``..``), names longer
    than 200 characters, non-PDF extensions, and Windows reserved device stems.
    Valid Unicode and common punctuation (e.g. ``# & ( ) [ ]``) are preserved.
    """
    raw = str(raw_name) if raw_name is not None else ""
    decoded = _unquote_bounded(raw)
    if _CONTROL_CHARS_RE.search(raw) or _CONTROL_CHARS_RE.search(decoded):
        return None

    name = Path(raw.replace("\\", "/")).name
    decoded_name = Path(decoded.replace("\\", "/")).name
    if not name or name != decoded_name:
        if _CONTROL_CHARS_RE.search(decoded_name):
            return None
        name = decoded_name

    invalid_format = (
        not name
        or name in (".", "..")
        or len(name) > 200
        or not name.lower().endswith(".pdf")
    )
    if invalid_format or _CONTROL_CHARS_RE.search(name):
        return None
    if _UNSAFE_FILENAME_CHARS_RE.search(name) or _UNSAFE_FILENAME_CHARS_RE.search(decoded_name):
        return None
    if Path(name).stem.strip().upper() in _WINDOWS_RESERVED:
        return None
    return name
