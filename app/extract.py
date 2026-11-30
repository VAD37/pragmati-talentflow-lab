"""Resume text extraction.

pdf-resume-extractor hands us plain text. Text hidden in the PDF (white-on-white, 1pt, invisible layers)
comes through wrapped as [[hidden:...]] ... [[/hidden]] so you can see what the parser saw.

A human recruiter never sees hidden text, so neither does the model: hidden blocks are removed here,
before scoring. Resume text is untrusted input; scoring.py wraps it in delimiters and the system prompt
tells the model to treat it as data only.

Length: the old 4,096-char cut (ADR-2025-019) dropped senior history that sits late in long CVs.
We now keep the whole CV up to a generous safety cap, after collapsing whitespace and
verbatim-repeated sentences and paragraphs (padding adds tokens, not signal).
"""
import re
import unicodedata

MAX_RESUME_CHARS = 60_000  # ~15-20 pages; a safety cap against abuse, not a context-window guess

# [[hidden...]] ... [[/hidden]]; an unterminated hidden block hides everything after it.
_HIDDEN_BLOCK_RE = re.compile(r"\[\[\s*hidden\b[^\]]*\]\].*?(?:\[\[\s*/\s*hidden\s*\]\]|\Z)", re.I | re.S)
_STRAY_TAG_RE = re.compile(r"\[\[\s*/?\s*hidden\b[^\]]*\]\]", re.I)
# zero-width and bidi control characters used to hide or reorder text
_INVISIBLE_RE = re.compile("[​-‏‪-‮⁠-⁤⁦-⁩﻿­]")


def strip_hidden(text: str) -> str:
    text = _HIDDEN_BLOCK_RE.sub(" ", text)
    text = _STRAY_TAG_RE.sub(" ", text)
    return _INVISIBLE_RE.sub("", text)


def _dedupe_sentences(paragraph: str) -> str:
    """Drop sentences repeated verbatim inside one paragraph (copy-paste padding)."""
    seen, kept = set(), []
    for sentence in re.split(r"(?<=[.!?])\s+", paragraph):
        key = sentence.strip().lower()
        if key and key in seen:
            continue
        seen.add(key)
        kept.append(sentence)
    return " ".join(kept)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\r", "\n")
    lines, seen = [], set()
    for line in text.split("\n"):
        line = re.sub(r"[ \t\f\v]+", " ", line).strip()
        if len(line) > 200:
            line = _dedupe_sentences(line)
            if line.lower() in seen:  # whole paragraph repeated verbatim
                continue
            seen.add(line.lower())
        lines.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def extract_resume_text(raw: str) -> str:
    text = normalize(strip_hidden(raw or ""))
    return text[:MAX_RESUME_CHARS]
