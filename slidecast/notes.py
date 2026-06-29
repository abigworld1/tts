from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import textwrap

from .errors import SlidecastError


SLIDE_HEADING_RE = re.compile(r"^\s*Slide\s+(\d+)\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class SlideNote:
    number: int
    text: str


def parse_notes(path: Path) -> list[SlideNote]:
    if not path.exists():
        raise SlidecastError(f"Speaker note file not found: {path}")

    slides: list[SlideNote] = []
    current_number: int | None = None
    current_lines: list[str] = []

    for line_number, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        match = SLIDE_HEADING_RE.match(raw_line)
        if match:
            if current_number is not None:
                slides.append(SlideNote(current_number, normalize_text("\n".join(current_lines))))
            current_number = int(match.group(1))
            current_lines = []
            continue

        if current_number is None and raw_line.strip():
            raise SlidecastError(
                f"Unexpected text before the first 'Slide N' heading in {path}:{line_number}"
            )
        current_lines.append(raw_line)

    if current_number is not None:
        slides.append(SlideNote(current_number, normalize_text("\n".join(current_lines))))

    if not slides:
        raise SlidecastError(f"No slides were found in note file: {path}")

    expected = list(range(1, len(slides) + 1))
    actual = [slide.number for slide in slides]
    if actual != expected:
        raise SlidecastError(
            f"Slide headings must be contiguous from 1. Found: {actual[:12]}"
            + ("..." if len(actual) > 12 else "")
        )

    empty = [slide.number for slide in slides if not slide.text]
    if empty:
        raise SlidecastError(f"Empty speaker notes for slide(s): {empty}")

    return slides


def normalize_text(text: str) -> str:
    text = text.replace("\u00a0", " ")
    text = re.sub(r"([.!?])(?=[A-Z0-9])", r"\1 ", text)
    text = re.sub(r"([。！？])(?=\S)", r"\1 ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def split_text_for_tts(text: str, max_chars: int = 220) -> list[str]:
    """Split prose into one-sentence subtitle/TTS chunks."""
    if max_chars < 40:
        raise ValueError("max_chars must be at least 40")

    sentences = _split_sentences(text)
    chunks: list[str] = []

    for sentence in sentences:
        if len(sentence) > max_chars:
            chunks.extend(_split_long_sentence(sentence, max_chars))
        else:
            chunks.append(sentence)

    return chunks


def wrap_subtitle_text(text: str, width: int = 54) -> str:
    return "\n".join(
        textwrap.wrap(
            text,
            width=width,
            break_long_words=False,
            break_on_hyphens=False,
        )
    )


def _split_sentences(text: str) -> list[str]:
    placeholder = "<<SLIDECAST_DOT>>"
    protected = re.sub(r"\b([A-Za-z]\d+)\.", rf"\1{placeholder}", text)
    parts = re.split(r"(?<=[.!?。！？])\s+", protected)
    return [part.replace(placeholder, ".").strip() for part in parts if part.strip()]


def _split_long_sentence(sentence: str, max_chars: int) -> list[str]:
    words = sentence.split()
    chunks: list[str] = []
    current = ""

    for word in words:
        candidate = f"{current} {word}".strip()
        if current and len(candidate) > max_chars:
            chunks.append(current)
            current = word
        else:
            current = candidate

    if current:
        chunks.append(current)

    return chunks
