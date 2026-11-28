"""Resume text extraction.

pdf-resume-extractor hands us plain text. Text hidden in the PDF (white-on-white, 1pt, invisible layers)
comes through wrapped as [[hidden:...]] ... [[/hidden]] so you can see what the parser saw.
"""

LEGACY_PDF_MAX_CHARS = 4096  # ADR-2025-019: kept short because "Vietnamese tokenization was flaky"


def extract_resume_text(raw: str) -> str:
    return raw[:LEGACY_PDF_MAX_CHARS]
