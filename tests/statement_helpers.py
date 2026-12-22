import json
from typing import Any

from helpers import AVATAR, run
from mindavatar.core.mindfile import TranscriptPiece
from mindavatar.core.settings import Settings
from mindavatar.core.speakers import SpeakersFile
from quality_helpers import sentence
from speaker_helpers import add_source

# 120 pieces of 20 words and 15 seconds: a talk the quality check calls good (duration 1800 s).
GOOD_PIECES = 120


def talk(speakers: dict[int, str] | None = None) -> list[TranscriptPiece]:
    marks = speakers or {}
    return [
        TranscriptPiece(
            start_s=i * 15.0,
            end_s=(i + 1) * 15.0,
            text=sentence(i, 20),
            speaker=marks.get(i, "person"),  # type: ignore[arg-type]
        )
        for i in range(GOOD_PIECES)
    ]


def marked_source(
    settings: Settings,
    source_id: str,
    *,
    when: str,
    talk_kind: str = "interview",
    other_share: float = 0.3,
    pieces: list[TranscriptPiece] | None = None,
    state: str = "transcribed",
) -> None:
    add_source(settings, source_id, pieces or talk(), when=when)
    folder = settings.library_dir / AVATAR / "sources" / source_id
    meta_path = folder / "meta.json"
    meta: dict[str, Any] = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["talk_kind"] = talk_kind
    meta["state"] = state
    meta_path.write_text(json.dumps(meta) + "\n", encoding="utf-8")
    saved = SpeakersFile(
        source_id=source_id,
        batch_id="b",
        transcript_sha256_before="x",
        transcript_sha256_after="y",
        pieces=GOOD_PIECES,
        chunks=2,
        chunk_problems={},
        seconds={"person": 1.0 - other_share, "other": other_share},
        share={"person": 1.0 - other_share, "other": other_share},
        marked_at="2026-12-16T00:00:00Z",
    )
    (folder / "speakers.json").write_text(saved.model_dump_json(), encoding="utf-8")
    result, code = run("source quality", {"avatar_id": AVATAR, "source_id": source_id})
    assert code == 0, result
