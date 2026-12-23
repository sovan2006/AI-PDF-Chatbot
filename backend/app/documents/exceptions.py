class DocumentValidationError(ValueError):
    """Invalid document upload."""


class UnsupportedMediaType(DocumentValidationError):
    """Unsupported document content type."""


class UploadTooLarge(DocumentValidationError):
    """Document exceeds the configured upload limit."""


class PDFValidationError(DocumentValidationError):
    """PDF structure or content is invalid."""


class ValidationUnavailable(RuntimeError):
    """The document validation process is unavailable."""
