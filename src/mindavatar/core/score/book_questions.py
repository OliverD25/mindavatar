"""Score questions for a book author: one written question per hidden passage of his own book.

A book has no interviewer, so a helper writes the question a person might ask that the
passage answers. The real answer is the passage itself, read from the library, never from
the model.
"""

import re
from typing import Any

from pydantic import BaseModel, Field

from mindavatar.core.model.batches import Batch, JobItem, read_items, read_results
from mindavatar.core.model.kinds import JobKind, register_kind
from mindavatar.core.own_sections import read_own_sections
from mindavatar.core.score.kinds import PairKind
from mindavatar.core.settings import Settings
from mindavatar.core.sources import read_library_sources

BOOK_QUESTION_KIND = "book-question"
BOOK_MODE = "book"
QUOTE_RUN = 6  # this many words in a row shared with the passage make the question a quote

BOOK_QUESTION_INSTRUCTIONS = """\
You write one test question for an AI avatar of a person who left a written
work, not interviews. Each item is one numbered passage of the person's own
book. Later the avatar will get your question without the passage, and its
answer will be compared with the passage. So the question must be one that
this passage answers, asked the way a thoughtful reader or a friend might ask
the person face to face.

Input fields: person, source_id, title, book, section, passage.

Output:
  question  one question to the person, in plain modern English, addressed
            to him or her as "you". At most 300 characters.
  kind      "opinion" (what he or she thinks, believes or advises), "fact"
            (a fact about his or her life, people or events), "story" (the
            passage mostly tells a story or an example) or "other".

Rules:
- Neutral: the question must not hint at the answer, take a side or contain
  the passage's own reasoning. Ask "How do you deal with people who wrong
  you?", not "Why should we forgive people who wrong us, since they act from
  ignorance?".
- Never quote the passage. Do not copy any run of five or more of its words,
  and avoid its rare or old-fashioned words and its images. Name a topic in
  your own common words.
- One question only, not two joined by "and". No mention of the book, the
  passage, the section or the translation.
- If the passage is a list (for example of what the person learned from
  whom), ask about the main topic of the list ("What did you learn from your
  family about how to live?").

Example (made up; "Ada Example" is a placeholder). Passage: "When the tools
break, do not curse them; the hand that blames the hammer forgets its own
haste. Mend what can be mended and begin again before evening." Output:
{"question": "What do you do when your work goes wrong because something
breaks?", "kind": "opinion"}
"""


class BookQuestionIn(BaseModel):
    person: str
    source_id: str
    title: str
    book: int
    section: int
    passage: str


class BookQuestionOut(BaseModel):
    question: str = Field(min_length=1, max_length=300)
    kind: PairKind


register_kind(
    JobKind(
        name=BOOK_QUESTION_KIND,
        instructions=BOOK_QUESTION_INSTRUCTIONS,
        input_model=BookQuestionIn,
        output_model=BookQuestionOut,
        model_hint="normal",
    )
)

_WORD = re.compile(r"[a-z]+")


def _runs(text: str) -> set[tuple[str, ...]]:
    words = _WORD.findall(text.lower())
    return {tuple(words[i : i + QUOTE_RUN]) for i in range(len(words) - QUOTE_RUN + 1)}


def quotes_passage(question: str, passage: str) -> bool:
    return bool(_runs(question) & _runs(passage))


def book_items(
    person: str, avatar_id: str, held: list[str], settings: Settings
) -> tuple[list[JobItem], list[str]]:
    """One item per hidden passage; ids of hidden passages without section text come back too."""
    own = read_own_sections(avatar_id, settings)
    metas = read_library_sources(avatar_id, settings)
    items: list[JobItem] = []
    missing: list[str] = []
    for sid in held:
        section = own.get(sid)
        if section is None or sid not in metas:
            missing.append(sid)
            continue
        value = BookQuestionIn(
            person=person,
            source_id=sid,
            title=metas[sid].title,
            book=section.book,
            section=section.section,
            passage=section.text,
        )
        items.append(JobItem(item_id=sid, input=value.model_dump(mode="json")))
    return items, missing


def book_rows(
    batch: Batch, avatar_id: str, held: set[str], settings: Settings
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    results = read_results(batch)
    own = read_own_sections(avatar_id, settings)
    metas = read_library_sources(avatar_id, settings)
    rows: list[dict[str, Any]] = []
    counts = {"answered": 0, "not_hidden": 0, "quotes_passage": 0}
    for item in read_items(batch):
        out = results.get(item.item_id)
        sid = item.input["source_id"]
        if not isinstance(out, BookQuestionOut):
            continue
        counts["answered"] += 1
        if sid not in held or sid not in metas or sid not in own:
            counts["not_hidden"] += 1
            continue
        passage = own[sid].text
        if quotes_passage(out.question, passage):
            counts["quotes_passage"] += 1
            continue
        rows.append(
            {
                "id": f"{sid}.q1",
                "source_id": sid,
                "date": metas[sid].date.isoformat(),
                "question": out.question.strip(),
                "answer_text": passage,
                "kind": out.kind,
                "mode": BOOK_MODE,
            }
        )
    return rows, counts
