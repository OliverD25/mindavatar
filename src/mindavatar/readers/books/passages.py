import re

from pydantic import BaseModel, ConfigDict

from mindavatar.readers.books.epub import Chapter

MIN_WORDS = 150
MAX_WORDS = 300

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


class Passage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    book_id: str
    chapter: str
    position: int
    text: str


def _words(text: str) -> int:
    return len(text.split())


def _units(paragraph: str) -> list[str]:
    """The paragraph, or pieces of it when it alone is over the limit."""
    if _words(paragraph) <= MAX_WORDS:
        return [paragraph]
    pieces: list[str] = []
    current: list[str] = []
    for sentence in _SENTENCE_END.split(paragraph):
        words = sentence.split()
        while len(words) > MAX_WORDS:
            if current:
                pieces.append(" ".join(current))
                current = []
            pieces.append(" ".join(words[:MAX_WORDS]))
            words = words[MAX_WORDS:]
        if current and _words(" ".join(current)) + len(words) > MAX_WORDS:
            pieces.append(" ".join(current))
            current = []
        current.extend(words)
    if current:
        pieces.append(" ".join(current))
    return pieces


def _cut_chapter(chapter: Chapter) -> list[str]:
    texts: list[str] = []
    current: list[str] = []
    count = 0
    for paragraph in chapter.paragraphs:
        for unit in _units(paragraph):
            size = _words(unit)
            if current and count + size > MAX_WORDS:
                texts.append("\n\n".join(current))
                current, count = [], 0
            current.append(unit)
            count += size
    if current:
        last = "\n\n".join(current)
        if texts and count < MIN_WORDS and _words(texts[-1]) + count <= MAX_WORDS:
            texts[-1] = f"{texts[-1]}\n\n{last}"
        else:
            texts.append(last)
    return texts


def cut_passages(book_id: str, chapters: list[Chapter]) -> list[Passage]:
    """Passages of about 150 to 300 words. One passage never crosses a chapter."""
    passages: list[Passage] = []
    for chapter in chapters:
        for text in _cut_chapter(chapter):
            position = len(passages) + 1
            passages.append(
                Passage(
                    id=f"{book_id}-p{position}",
                    book_id=book_id,
                    chapter=chapter.title,
                    position=position,
                    text=text,
                )
            )
    return passages
