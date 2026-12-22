from typing import Any

from mindavatar.core.answer import NO_SOURCE_LINE, READING_HEADING, SAID_HEADING
from mindavatar.core.ask import _avatar_name, ask
from mindavatar.core.commands import CommandRefused
from mindavatar.core.index.embedder import Embedder
from mindavatar.core.label import LABEL
from mindavatar.core.settings import Settings
from mindavatar.core.sources import require_avatar

SUMMARY_HEADING = "Where they agree, where they differ, what each would do"


def _sources(said: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for s in said:
        key = str(s["source_id"])
        if key not in seen:
            seen.add(key)
            out.append({k: s[k] for k in ("source_id", "title", "date", "link")})
    return out


def _part(avatar_id: str, name: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "avatar_id": avatar_id,
        "avatar_name": name,
        "label": LABEL,
        "no_source": data["no_source"],
        "no_source_line": data["no_source_line"],
        "said_heading": data["said_heading"],
        "said": data["said"],
        "book_facts": data["book_facts"],
        "map_lines": data["map_lines"],
        "reading_heading": data["reading_heading"],
        "sources": _sources(data["said"]),
        "brief": data["brief"],
    }


def _council_brief(question: str, as_of: int | None, parts: list[dict[str, Any]]) -> str:
    names = ", ".join(p["avatar_name"] for p in parts)
    out = [
        f"Run a council of {names} on one question, in three ordered steps. "
        "You write all of it. Each avatar's part below is the only material for that avatar.",
        f"Question: {question}",
    ]
    if as_of is not None:
        out.append(f"As of {as_of}: use only what each had said and written up to the end of it.")
    out += [
        "Rules for every step:",
        "- Model text is never a quote. Quotation marks only for exact words from an avatar's "
        f'"{SAID_HEADING}" list below, each with its date, title and link. Do not change a word.',
        f"- Every avatar part carries its own label, word for word: {LABEL}",
        "- One avatar's words are never shown as another's. Keep each avatar under its own "
        "name, with its own sources.",
        "- Write each avatar only from its own part and its own map lines. Never from what you "
        "know of the person, and never from another avatar's part.",
        "- An avatar marked NO SOURCE says so in its part, with the line "
        f'"{NO_SOURCE_LINE}", and its guess stays short and marked as a guess.',
        "",
        "Step 1. The answers. One block per avatar, in the order below. Each block: its name, "
        f'its label, the heading "{SAID_HEADING}" with its exact words, then the heading '
        f'"{READING_HEADING}": a short guess in that avatar\'s voice (the [style] lines of its '
        "part describe the voice). Say it is a guess.",
        "Step 2. The challenges. Each avatar answers the points the others made in step 1, one "
        "block per avatar, still only from its own sources and map lines. Where its own part "
        "gives nothing to answer with, it says so. Each block keeps its label. These are guesses "
        "too, never in quotation marks.",
        f'Step 3. The summary, under the heading "{SUMMARY_HEADING}". Neutral, in your own '
        "voice, not in any avatar's voice. Name three things: the points of agreement, the "
        "points of disagreement, and what each avatar would do. Label it as a summary of "
        f"guesses and end with the label: {LABEL}",
        "",
    ]
    for p in parts:
        mark = " (NO SOURCE)" if p["no_source"] else ""
        out += [f"=== Part of {p['avatar_name']} [{p['avatar_id']}]{mark} ===", p["brief"], ""]
    return "\n".join(out).rstrip()


def council(
    avatar_ids: list[str],
    question: str,
    settings: Settings,
    embedder: Embedder,
    *,
    as_of: int | None = None,
    limit: int = 5,
    books: bool = True,
) -> dict[str, Any]:
    ids = list(dict.fromkeys(a.strip() for a in avatar_ids if a.strip()))
    if len(ids) < 2:
        raise CommandRefused(
            "a council needs at least two different avatars",
            hint="give them as --avatars a,b; for one avatar use 'ask'",
        )
    for avatar_id in ids:
        require_avatar(avatar_id, settings)
    parts = [
        _part(
            avatar_id,
            _avatar_name(avatar_id, settings),
            ask(avatar_id, question, settings, embedder, as_of=as_of, limit=limit, books=books),
        )
        for avatar_id in ids
    ]
    return {
        "label": LABEL,
        "question": question,
        "as_of": as_of,
        "avatars": ids,
        "parts": parts,
        "summary_heading": SUMMARY_HEADING,
        "brief": _council_brief(question, as_of, parts),
    }
