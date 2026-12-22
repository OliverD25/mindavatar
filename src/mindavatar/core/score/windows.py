from collections.abc import Sequence

from mindavatar.core.mindfile import TranscriptPiece
from mindavatar.core.model.batches import JobItem
from mindavatar.core.score.kinds import QaPairsIn, Turn
from mindavatar.core.speakers import word_count

MAX_WORDS = 5000
OVERLAP_WORDS = 300
OTHER_LABEL = "Other"
UNSURE_LABEL = "Unsure"


def to_turns(pieces: Sequence[TranscriptPiece], person: str) -> list[Turn]:
    """Joins neighbouring pieces of one speaker into numbered turns."""
    labels = {"person": person, "other": OTHER_LABEL, "unsure": UNSURE_LABEL}
    turns: list[Turn] = []
    for piece in pieces:
        label = labels[piece.speaker]
        if turns and turns[-1].speaker == label:
            last = turns[-1]
            turns[-1] = last.model_copy(
                update={"end_s": piece.end_s, "text": f"{last.text} {piece.text}"}
            )
        else:
            turns.append(
                Turn(
                    n=len(turns) + 1,
                    speaker=label,
                    start_s=piece.start_s,
                    end_s=piece.end_s,
                    text=piece.text,
                )
            )
    return turns


def cut_windows(turns: Sequence[Turn]) -> list[list[Turn]]:
    """Windows of about MAX_WORDS words that share a few turns at the seams."""
    windows: list[list[Turn]] = []
    lo = 0
    while lo < len(turns):
        hi, words = lo, 0
        while hi < len(turns) and (hi == lo or words + word_count(turns[hi].text) <= MAX_WORDS):
            words += word_count(turns[hi].text)
            hi += 1
        windows.append(list(turns[lo:hi]))
        if hi >= len(turns):
            break
        back, shared = hi, 0
        while back - 1 > lo + 1 and shared + word_count(turns[back - 1].text) <= OVERLAP_WORDS:
            back -= 1
            shared += word_count(turns[back].text)
        lo = max(back, lo + 1)
    return windows


def window_items(
    person: str, source_id: str, title: str, date: str, pieces: Sequence[TranscriptPiece]
) -> list[JobItem]:
    windows = cut_windows(to_turns(pieces, person))
    items: list[JobItem] = []
    for number, window in enumerate(windows, start=1):
        payload = QaPairsIn(
            person=person,
            source_id=source_id,
            title=title,
            date=date,
            part=number,
            parts=len(windows),
            turns=window,
        )
        items.append(
            JobItem(item_id=f"{source_id}.{number}", input=payload.model_dump(mode="json"))
        )
    return items
