import re
import unicodedata


def clean_text(text):
    if not isinstance(text, str):
        return ""

    # Normalize compatibility ligatures / full-width forms while preserving accents & scripts
    text = unicodedata.normalize("NFKC", text)

    # Remove null characters
    text = text.replace("\x00", " ")

    # Replace multiple horizontal spaces/tabs
    text = re.sub(r"[ \t]+", " ", text)

    # Replace excessive line breaks
    text = re.sub(r"\n{3,}", "\n\n", text)

    # Remove horizontal whitespace before punctuation without collapsing newlines
    text = re.sub(r"[ \t]+([.,!?;:])", r"\1", text)

    return text.strip()


def clean_documents(documents):
    if documents is None:
        raise ValueError("Documents cannot be None.")

    cleaned_documents = []
    for document in documents:
        cleaned_content = clean_text(document.page_content)
        if not cleaned_content:
            continue
        document.page_content = cleaned_content
        cleaned_documents.append(document)

    print(f"Original Documents: {len(documents)}")
    print(f"Cleaned Documents: {len(cleaned_documents)}")
    return cleaned_documents
