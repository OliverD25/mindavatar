import re
from dataclasses import dataclass

from mindavatar.core.commands import CommandRefused

_START = re.compile(r"^\*\*\* ?START OF (?:THE|THIS) PROJECT GUTENBERG.*$", re.MULTILINE)
_END = re.compile(r"^\*\*\* ?END OF (?:THE|THIS) PROJECT GUTENBERG.*$", re.MULTILINE)

_ORDINALS = {
    word: number
    for number, word in enumerate(
        "FIRST SECOND THIRD FOURTH FIFTH SIXTH SEVENTH EIGHTH NINTH TENTH ELEVENTH TWELFTH "
        "THIRTEENTH FOURTEENTH FIFTEENTH".split(),
        start=1,
    )
}
_BOOK_HEADING = re.compile(rf"^(?:THE\s+)?({'|'.join(_ORDINALS)})\s+BOOK\s*$")
_NUMBERED_BOOK_HEADING = re.compile(r"^BOOK\s+([IVXL]+|\d+)\s*$")
# What follows the last book; the numbered sections stop there.
_BACK_MATTER = re.compile(r"^(APPENDIX|NOTES|FOOTNOTES|GLOSSARY|INDEX)\b")
# The period is missing in some editions ("XXIII Consider ..."); then two letters and a capital.
_SECTION_HEADING = re.compile(r"^([IVXLC]+)(?:\.\s+|(?<=[IVXLC]{2})\s+(?=[A-Z]))(\S.*)$")
MAX_SKIP = 2  # an edition may leave a number out (book 2 of Gutenberg #2680 has no section V)
_ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}


@dataclass(frozen=True)
class Section:
    book: int
    number: int
    text: str


def roman_to_int(text: str) -> int:
    total = 0
    for i, ch in enumerate(text):
        value = _ROMAN[ch]
        total += -value if i + 1 < len(text) and _ROMAN[text[i + 1]] > value else value
    return total


def strip_gutenberg(text: str) -> str:
    """The text between the Gutenberg start and end markers; without markers, all of it."""
    start, end = _START.search(text), _END.search(text)
    begin = start.end() if start else 0
    return text[begin : end.start() if end and end.start() >= begin else len(text)]


def _book_number(line: str) -> int | None:
    match = _BOOK_HEADING.match(line)
    if match:
        return _ORDINALS[match.group(1)]
    numbered = _NUMBERED_BOOK_HEADING.match(line)
    if numbered:
        value = numbered.group(1)
        return int(value) if value.isdigit() else roman_to_int(value)
    return None


def split_sections(text: str) -> list[Section]:
    """Cut the text of a book into its numbered sections.

    A line "II. ..." opens section 2 only when the previous section of the same book was 1 (or up
    to MAX_SKIP numbers lower), so a Roman numeral inside a sentence never splits a section.
    """
    sections: list[Section] = []
    book: int | None = None
    number = 0
    chunk: list[str] = []

    def flush() -> None:
        if book is not None and number and chunk:
            body = " ".join(" ".join(chunk).split())
            if body:
                sections.append(Section(book, number, body))
        chunk.clear()

    for line in strip_gutenberg(text).splitlines():
        heading = _book_number(line)
        if heading is not None:
            flush()
            book, number = heading, 0
            continue
        if book is not None and _BACK_MATTER.match(line):
            flush()
            book, number = None, 0
            continue
        if book is None:
            continue
        match = _SECTION_HEADING.match(line)
        value = roman_to_int(match.group(1)) if match else 0
        if match and number < value <= number + 1 + MAX_SKIP:
            flush()
            number = value
            chunk.append(match.group(2))
        elif number:
            chunk.append(line)
    flush()
    if not sections:
        raise CommandRefused(
            "no numbered sections found",
            hint="the text needs book headings like 'THE SECOND BOOK' and sections like 'I. ...'",
        )
    return sections


def section_source_id(book_id: str, book: int, number: int) -> str:
    return f"{book_id}-b{book}s{number}"


def section_anchor(book: int, number: int) -> str:
    return f"book-{book}-section-{number}"


def gutenberg_page_url(url: str) -> str:
    """The ebook page of a Gutenberg file url; any other url is returned as it is."""
    match = re.search(r"gutenberg\.org/(?:cache/epub|ebooks|files)/(\d+)", url)
    return f"https://www.gutenberg.org/ebooks/{match.group(1)}" if match else url
