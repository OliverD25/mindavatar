import random
import secrets
from typing import Any

from mindavatar.core.commands import CommandRefused
from mindavatar.core.mindfile import TranscriptPiece
from mindavatar.core.settings import Settings
from mindavatar.core.sources import read_library_sources, require_avatar, sort_key, youtube_video_id
from mindavatar.core.speakers import (
    TRANSCRIPT_FILE,
    is_marked,
    read_pieces,
    sha256_of,
    source_folder,
)

PASSAGE = 3
TEXT_CHARS = 300


def cut(text: str) -> str:
    return text if len(text) <= TEXT_CHARS else text[: TEXT_CHARS - 1].rstrip() + "…"


def minute_link(url: str, seconds: float) -> str:
    if youtube_video_id(url) is None:
        return url
    return f"{url}{'&' if '?' in url else '?'}t={int(seconds)}s"


def sample_passages(
    avatar_id: str, settings: Settings, *, n: int, seed: int | None, speaker: str
) -> dict[str, Any]:
    require_avatar(avatar_id, settings)
    if n < 1:
        raise CommandRefused("n must be 1 or more", hint="ask for at least one passage")
    metas = read_library_sources(avatar_id, settings)
    transcripts: dict[str, list[TranscriptPiece]] = {}
    for sid in sorted(metas, key=lambda s: sort_key(metas[s])):
        folder = source_folder(settings, avatar_id, sid)
        path = folder / TRANSCRIPT_FILE
        if path.is_file() and is_marked(folder, sha256_of(path)):
            transcripts[sid] = read_pieces(path)
    # One position per middle piece, so a source is picked in proportion to its length.
    positions = [
        (sid, k)
        for sid, pieces in transcripts.items()
        for k in range(1, len(pieces) - 1)
        if speaker == "any" or pieces[k].speaker == speaker
    ]
    used = seed if seed is not None else secrets.randbelow(2**31)
    chosen = sorted(random.Random(used).sample(positions, min(n, len(positions))))
    passages: list[dict[str, Any]] = []
    for sid, k in chosen:
        meta = metas[sid]
        part = transcripts[sid][k - 1 : k - 1 + PASSAGE]
        passages.append(
            {
                "source_id": sid,
                "title": meta.title,
                "date": meta.date.isoformat(),
                "link": minute_link(meta.url, part[0].start_s),
                "pieces": [
                    {
                        "start_s": p.start_s,
                        "end_s": p.end_s,
                        "speaker": p.speaker,
                        "confidence": p.speaker_confidence,
                        "text": cut(p.text),
                    }
                    for p in part
                ],
            }
        )
    return {
        "seed": used,
        "speaker": speaker,
        "marked_sources": len(transcripts),
        "passages_available": len(positions),
        "passages": passages,
    }
