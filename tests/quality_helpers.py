import json
from pathlib import Path

from mindavatar.core.mindfile import TranscriptPiece
from mindavatar.core.settings import Settings

_COMMON = "the we to and of it is that you in so this for with about have can what not".split()
_MADE_UP = (
    "lathe gasket bracket tinker widget lever solder rivet spindle gimbal cobbler "
    "anvil bellows crucible dowel ferrule grommet hasp"
).split()


def sentence(index: int, words: int) -> str:
    """Made-up English text that differs from the text of its neighbours."""
    pool = [w for pair in zip(_COMMON, _MADE_UP, strict=False) for w in pair]
    return " ".join(
        pool[(index * 7 + i) % len(pool)] + (str(index) if i == 0 else "") for i in range(words)
    )


def build(
    count: int,
    words: int,
    *,
    piece_s: float = 10.0,
    gap_s: float = 0.0,
    start_s: float = 0.0,
    first_index: int = 0,
) -> list[TranscriptPiece]:
    """`count` pieces of `words` words, `piece_s` long, with `gap_s` of silence between."""
    pieces: list[TranscriptPiece] = []
    at = start_s
    for i in range(count):
        pieces.append(
            TranscriptPiece(
                start_s=at,
                end_s=at + piece_s,
                text=sentence(first_index + i, words),
                speaker="person",
            )
        )
        at += piece_s + gap_s
    return pieces


def piece(start_s: float, end_s: float, text: str) -> TranscriptPiece:
    return TranscriptPiece(start_s=start_s, end_s=end_s, text=text, speaker="person")


def write_transcript(
    settings: Settings, avatar_id: str, source_id: str, pieces: list[TranscriptPiece]
) -> Path:
    folder = settings.library_dir / avatar_id / "sources" / source_id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "transcript.jsonl"
    lines = [
        json.dumps(p.model_dump(mode="json", exclude_none=True), ensure_ascii=False) for p in pieces
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return path
