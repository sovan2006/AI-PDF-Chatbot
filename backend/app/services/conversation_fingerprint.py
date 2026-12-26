import hashlib
import json

from app.schemas.conversation import ConversationTurnRequest

FINGERPRINT_VERSION = 1


def build_request_fingerprint(
    request: ConversationTurnRequest,
) -> str:
    payload = {
        "version": FINGERPRINT_VERSION,
        "query": request.query,
        "answer_language": request.answer_language,
        "top_k": request.top_k,
        "document_ids": (
            sorted(str(item) for item in request.document_ids)
            if request.document_ids is not None
            else None
        ),
    }

    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")

    return hashlib.sha256(canonical).hexdigest()
