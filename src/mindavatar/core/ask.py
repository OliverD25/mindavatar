import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel

from mindavatar.core.answer import (
    NO_SOURCE_LINE,
    READING_HEADING,
    SAID_HEADING,
    AboutSourceError,
    Answer,
    SaidPoint,
    SourceRef,
    require_own_words_sources,
)
from mindavatar.core.beliefmap.inputs import read_sources
from mindavatar.core.commands import CommandRefused
from mindavatar.core.holdout import held_out_ids
from mindavatar.core.index import Hit, search
from mindavatar.core.index.embedder import Embedder
from mindavatar.core.label import LABEL
from mindavatar.core.settings import Settings

# A statement is a real match only when its meaning is at least this close to the question
# (cosine of the unit vectors). A shared word is not enough: the word search joins the
# question words with OR, so almost every question shares some word. Measured on the
# Jensen Huang library, 2026-12-16: questions on his topics scored 0.58-0.72, questions
# outside them (a recipe, a football club, dog training) 0.39-0.51. To tune on the stage 4 score.
WEAK_COSINE = 0.55
BOOK_FACTS = 3
BOOK_MARK = "fact from a book about him, not his words"

_BELIEF_SECTIONS = ("beliefs", "mental-models", "timeline")
_PLACEHOLDERS = ("Not built yet.", "No claims found in the sources.")
_DATE_RE = re.compile(r"^(?:-\s*)?(\d{4})\b")
_SRC_RE = re.compile(r"\[src:([^@\]\s]+)")
_STOP = {
    "what", "when", "where", "which", "who", "whom", "whose", "why", "how", "does", "did",
    "about", "would", "could", "should", "with", "from", "that", "this", "these", "those",
    "they", "them", "their", "there", "have", "has", "had", "your", "you", "are", "was",
    "were", "will", "into", "than", "then", "and", "for", "the",
}  # fmt: skip


class MapLine(BaseModel):
    section: str
    text: str


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", text.lower()) if len(w) >= 4 and w not in _STOP}


def map_lines(
    avatar_id: str,
    settings: Settings,
    question: str,
    *,
    sections: tuple[str, ...] = _BELIEF_SECTIONS,
    as_of: int | None = None,
    matching: int = 5,
    top: int = 3,
    style: int = 3,
) -> list[MapLine]:
    """Map lines for a question.

    Simple method: from the given sections, the `matching` lines sharing the most words
    (4 letters or more, no question words) with the question, then the first `top` lines of
    the beliefs file (the map writer puts the strongest first), then `style` lines of the
    style file. With as_of, a line is dropped when it starts with a later year or cites a
    source dated after that year (a source with no known date does not drop it). A line
    citing a talk hidden for the score is always dropped, so the test answers never leak.
    """
    wanted = _words(question)
    out: list[MapLine] = []
    seen: set[str] = set()

    def add(section: str, text: str) -> None:
        if text not in seen:
            seen.add(text)
            out.append(MapLine(section=section, text=text))

    years = _source_years(avatar_id, settings) if as_of is not None else {}
    hidden = held_out_ids(avatar_id, settings)
    entries = {s: _entries(settings.avatars_dir / avatar_id / "map" / f"{s}.md", as_of, years,
                           hidden)
               for s in (*sections, "style")}  # fmt: skip
    scored = [
        (len(wanted & _words(line)), section, line)
        for section in sections
        for line in entries[section]
    ]
    scored = [item for item in scored if item[0] > 0]
    scored.sort(key=lambda item: -item[0])
    for _, section, line in scored[:matching]:
        add(section, line)
    if "beliefs" in sections:
        for line in entries["beliefs"][:top]:
            add("beliefs", line)
    for line in entries["style"][:style]:
        add("style", line)
    return out


def _source_years(avatar_id: str, settings: Settings) -> dict[str, int]:
    path = settings.avatars_dir / avatar_id / "sources.jsonl"
    if not path.is_file():
        return {}
    return {sid: source.date.year for sid, source in read_sources(avatar_id, settings).items()}


def _entries(
    path: Path,
    as_of: int | None,
    years: dict[str, int] | None = None,
    hidden: set[str] | None = None,
) -> list[str]:
    if not path.is_file():
        return []
    lines: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line in _PLACEHOLDERS:
            continue
        if hidden and any(sid in hidden for sid in _SRC_RE.findall(line)):
            continue
        year = _DATE_RE.match(line)
        if as_of is not None:
            if year and int(year.group(1)) > as_of:
                continue
            if any(years.get(sid, 0) > as_of for sid in _SRC_RE.findall(line)) if years else False:
                continue
        lines.append(line)
    return lines


def _manifest(avatar_id: str, settings: Settings) -> dict[str, Any]:
    path = settings.avatars_dir / avatar_id / "avatar.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data if isinstance(data, dict) else {}


def _avatar_name(avatar_id: str, settings: Settings) -> str:
    return str(_manifest(avatar_id, settings).get("name") or avatar_id)


def _threshold(avatar_id: str, settings: Settings) -> float:
    """The avatar's own `weak_cosine` when its avatar.yaml sets one, else the global value."""
    own = _manifest(avatar_id, settings).get("weak_cosine")
    return float(own) if own is not None else WEAK_COSINE


def _ref(hit: Hit) -> SourceRef:
    return SourceRef(
        source_id=hit.source_id or "",
        url=hit.link or "",
        title=hit.title or "",
        date=hit.date,
    )


def _said_dict(hit: Hit) -> dict[str, Any]:
    return {
        "text": hit.text,
        "source_id": hit.source_id,
        "title": hit.title,
        "date": hit.date,
        "talk_kind": hit.talk_kind,
        "start_s": hit.start_s,
        "link": hit.link,
        "scores": hit.scores.model_dump(),
    }


def _book_dict(hit: Hit) -> dict[str, Any]:
    return {
        "kind": BOOK_MARK,
        "text": hit.text,
        "book_id": hit.book_id,
        "book_title": hit.title,
        "author": hit.author,
        "chapter": hit.chapter,
        "position": hit.position,
        "date": hit.date,
    }


def _check_own_words(avatar_id: str, settings: Settings, hits: list[Hit], name: str) -> None:
    roles = {sid: s.role for sid, s in read_sources(avatar_id, settings).items()}
    points = [SaidPoint(text=h.text, quotes=[h.text], refs=[_ref(h)]) for h in hits]
    answer = Answer(
        avatar_id=avatar_id,
        avatar_name=name,
        question="",
        said=points,
        no_source=not points,
    )
    try:
        require_own_words_sources(answer, roles)
    except AboutSourceError as error:
        raise CommandRefused(str(error), hint="rebuild the index; this is a bug") from error


def _said_lines(hits: list[dict[str, Any]]) -> list[str]:
    return [
        f'{i}. "{h["text"]}" ({h["date"]}, {h["title"]}) {h["link"] or "no link"}'
        for i, h in enumerate(hits, start=1)
    ]


def _brief(
    name: str,
    question: str,
    as_of: int | None,
    said: list[dict[str, Any]],
    books: list[dict[str, Any]],
    lines: list[MapLine],
) -> str:
    out = [f"Write the answer for {name}. Start with this label, word for word: {LABEL}"]
    out.append(f"Question: {question}")
    if as_of is not None:
        out.append(f"As of {as_of}: use only what he had said and written up to the end of it.")
    if said:
        out += [
            f'First part, under the heading "{SAID_HEADING}": give the statements below. '
            "They are his exact words. Put each in quotation marks, with its date, the talk "
            "title and the link, which opens the talk at that minute. Do not change a word.",
            *_said_lines(said),
        ]
    else:
        out += [
            f'First part, under the heading "{SAID_HEADING}": write exactly this line and '
            f"nothing else: {NO_SOURCE_LINE}",
            "No statement of his matched the question well enough. Do not offer a weak one "
            "as his words.",
        ]
    if books:
        out.append(
            f'Facts from books about him are not his words. Mention one only as "{BOOK_MARK}", '
            "never in the first part, never in quotation marks:"
        )
        out += [f"- {b['text']} ({b['author']}, {b['book_title']})" for b in books]
    out.append(
        f'Second part, under the heading "{READING_HEADING}": write a short guess in his style, '
        "using the map lines below. Build the guess on the dated statements of the first part "
        "first, and use the map lines only to fill gaps. Never put the guess in quotation marks. "
        "Never say or hint that he said it. Say it is a guess."
        + (" It may be short, because there is no source." if not said else "")
    )
    out += [f"- [{m.section}] {m.text}" for m in lines] or ["- (the map has no lines yet)"]
    out.append(f"End with the label again: {LABEL}")
    return "\n".join(out)


def ask(
    avatar_id: str,
    question: str,
    settings: Settings,
    embedder: Embedder,
    *,
    as_of: int | None = None,
    limit: int = 5,
    books: bool = True,
    use_map: bool = True,
    use_statements: bool = True,
) -> dict[str, Any]:
    found = search(
        avatar_id,
        question,
        settings,
        embedder,
        as_of=as_of,
        limit=max(limit, BOOK_FACTS),
        books=books,
    )
    name = _avatar_name(avatar_id, settings)
    cut = _threshold(avatar_id, settings)
    strong = [h for h in found.statements if h.scores.cosine >= cut][:limit]
    _check_own_words(avatar_id, settings, strong, name)
    said = [_said_dict(h) for h in strong] if use_statements else []
    book_facts = [_book_dict(h) for h in found.book_facts[:BOOK_FACTS]]
    lines = map_lines(avatar_id, settings, question, as_of=as_of) if use_map else []
    return {
        "label": LABEL,
        "avatar_id": avatar_id,
        "question": question,
        "as_of": as_of,
        "no_source": not said,
        "no_source_line": NO_SOURCE_LINE if not said else None,
        "said_heading": SAID_HEADING,
        "said": said,
        "book_facts": book_facts,
        "map_lines": [m.model_dump() for m in lines],
        "reading_heading": READING_HEADING,
        "brief": _brief(name, question, as_of, said, book_facts, lines),
    }


def apply_plan(
    avatar_id: str,
    plan: str,
    settings: Settings,
    embedder: Embedder,
    *,
    limit: int = 5,
) -> dict[str, Any]:
    found = search(avatar_id, plan, settings, embedder, limit=limit)
    name = _avatar_name(avatar_id, settings)
    cut = _threshold(avatar_id, settings)
    strong = [h for h in found.statements if h.scores.cosine >= cut][:limit]
    _check_own_words(avatar_id, settings, strong, name)
    said = [_said_dict(h) for h in strong]
    models = map_lines(
        avatar_id, settings, plan, sections=("mental-models",), top=0, style=0, matching=8
    )
    first = _entries(settings.avatars_dir / avatar_id / "map" / "mental-models.md", None)[:5]
    models += [
        MapLine(section="mental-models", text=t) for t in first if t not in {m.text for m in models}
    ]
    brief = [
        f"Review the plan below as {name} might, using only his mental models. "
        f"Start with this label, word for word: {LABEL}",
        f"Plan: {plan}",
        "Go through each mental model and say how it bears on the plan. Title this part "
        f'"{READING_HEADING}". '
        "It is a guess. Never put it in quotation marks and never say he said it.",
        *([f"- [{m.section}] {m.text}" for m in models] or ["- (no mental models yet)"]),
    ]
    if said:
        brief += [
            f'Then, under the heading "{SAID_HEADING}", give his related words, exact and in '
            "quotation marks, each with date, title and link:",
            *_said_lines(said),
        ]
    else:
        brief.append(f"No statement of his relates to the plan. Write: {NO_SOURCE_LINE}")
    brief.append(f"End with the label again: {LABEL}")
    return {
        "label": LABEL,
        "avatar_id": avatar_id,
        "plan": plan,
        "no_source": not said,
        "said_heading": SAID_HEADING,
        "said": said,
        "mental_models": [m.model_dump() for m in models],
        "reading_heading": READING_HEADING,
        "brief": "\n".join(brief),
    }
