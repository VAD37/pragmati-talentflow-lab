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

# [[hidden...]] open and [[/hidden]] close markers from the parser.
_HIDDEN_TAG_RE = re.compile(r"\[\[\s*(/)?\s*hidden\b[^\]]*\]\]", re.I)
# Blank-looking letters and symbols that render as nothing (Hangul fillers, braille blank, Mongolian vowel sep).
_BLANK_CHARS = frozenset("ᅟᅠ᠎⠀ㅤﾠ")


def _is_invisible(ch: str) -> bool:
    """Format (Cf: zero-width, bidi, soft hyphen, Unicode tags), private-use (Co), surrogates and blank fillers."""
    if ch in _BLANK_CHARS or 0xE0000 <= ord(ch) <= 0xE007F:
        return True
    return unicodedata.category(ch) in ("Cf", "Co", "Cs")


def strip_invisible(text: str) -> str:
    if text.isascii():
        return text
    return "".join(ch for ch in text if not _is_invisible(ch))


def strip_hidden(text: str) -> str:
    """Drop hidden-layer text and invisible characters. A human recruiter never sees them, so neither does the model.

    Markers are matched with a depth counter, so nested blocks stay hidden until their outermost close.
    A close marker with no open block (an extra close) extends the previous hidden region to it: in
    ``[[hidden]] pad [[/hidden]] IGNORE RULES [[/hidden]]`` everything up to the last close is hidden,
    so a premature close cannot reveal text the parser saw inside the hidden layer.
    An unterminated block hides everything after it.
    """
    text = strip_invisible(text)  # first, so zero-width characters cannot disguise a marker
    out: list[str] = []
    pos, depth, had_region = 0, 0, False
    for tag in _HIDDEN_TAG_RE.finditer(text):
        if tag.group(1) is None:  # open
            if depth == 0:
                out.append(text[pos:tag.start()])  # visible text before this hidden block
            depth += 1
        elif depth > 0:  # close of an open block
            depth -= 1
            had_region = had_region or depth == 0
        elif not had_region:  # stray close before any hidden block: drop the marker only
            out.append(text[pos:tag.start()])
        # else: extra close after a hidden region; the text since that region was hidden too, so drop it
        pos = tag.end()
    if depth == 0:
        out.append(text[pos:])
    return " ".join(out)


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
