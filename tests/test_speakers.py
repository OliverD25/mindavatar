from pathlib import Path

import pytest
from pydantic import ValidationError

from helpers import AVATAR, make_avatar
from mindavatar.core.mindfile import TranscriptPiece
from mindavatar.core.speaker_kind import SpeakerOut, cover_problem
from mindavatar.core.speakers import MAX_PIECES, make_chunks, person_pieces
from speaker_helpers import add_source, speakers, unmarked, work


def piece(words: int, index: int = 0) -> TranscriptPiece:
    return TranscriptPiece(
        start_s=index, end_s=index + 1, text=" ".join(["word"] * words), speaker="unsure"
    )


def runs(*spans: tuple[int, int]) -> SpeakerOut:
    return SpeakerOut.model_validate(
        {
            "runs": [
                {"from_i": a, "to_i": b, "speaker": "person", "confidence": 0.5} for a, b in spans
            ]
        }
    )


def test_chunks_stop_at_80_pieces_and_carry_six_pieces_of_context() -> None:
    chunks = make_chunks([piece(3, i) for i in range(200)])
    assert [(c.lo, c.hi) for c in chunks] == [(0, 80), (80, 160), (160, 200)]
    assert [c.no for c in chunks] == [1, 2, 3]
    assert [(c.context_lo, c.lo) for c in chunks] == [(0, 0), (74, 80), (154, 160)]
    assert MAX_PIECES == 80


def test_chunks_stop_at_2200_words() -> None:
    chunks = make_chunks([piece(1000, i) for i in range(5)])
    assert [(c.lo, c.hi, c.words) for c in chunks] == [(0, 2, 2000), (2, 4, 2000), (4, 5, 1000)]
    assert make_chunks([piece(2200, 0), piece(1, 1)])[0].hi == 1
    assert make_chunks([piece(2201, 0), piece(1, 1)])[0].hi == 1


def test_a_huge_piece_is_a_chunk_of_its_own_and_context_stays_in_the_chunk_before() -> None:
    chunks = make_chunks([piece(2, 0), piece(3000, 1), piece(2, 2)])
    assert [(c.lo, c.hi) for c in chunks] == [(0, 1), (1, 2), (2, 3)]
    assert [(c.context_lo, c.lo) for c in chunks] == [(0, 0), (0, 1), (1, 2)]
    assert make_chunks([]) == []


def test_output_validator_knows_order_and_overlap() -> None:
    assert len(runs((0, 3), (4, 4), (5, 9)).runs) == 3
    assert len(runs((0, 3), (6, 9)).runs) == 2  # a gap is the cover check's job
    for bad in ((0, 3), (3, 5)), ((4, 5), (0, 2)), ((5, 2),), ((0, 3), (0, 3)):
        with pytest.raises(ValidationError):
            runs(*bad)
    with pytest.raises(ValidationError):
        SpeakerOut.model_validate({"runs": []})
    with pytest.raises(ValidationError):
        SpeakerOut.model_validate(
            {"runs": [{"from_i": 0, "to_i": 1, "speaker": "host", "confidence": 0.5}]}
        )
    with pytest.raises(ValidationError):
        SpeakerOut.model_validate(
            {"runs": [{"from_i": 0, "to_i": 1, "speaker": "other", "confidence": 1.5}]}
        )


def test_cover_problem_names_gaps_and_wrong_ends() -> None:
    assert cover_problem(runs((10, 14), (15, 19)), 10, 19) is None
    assert cover_problem(runs((11, 19)), 10, 19) is not None
    assert cover_problem(runs((10, 12), (14, 19)), 10, 19) is not None
    assert cover_problem(runs((10, 17)), 10, 19) is not None
    assert cover_problem(runs((10, 25)), 10, 19) is not None


def test_person_pieces_filters_by_mark_and_confidence(tmp_path: Path) -> None:
    settings = make_avatar()
    add_source(settings, "a-one", unmarked(5))
    result, code = speakers()
    assert code == 0
    work(tmp_path, result.data["batch_id"])
    _, code = speakers()
    assert code == 0
    got = person_pieces(AVATAR, "a-one", settings)
    assert [p.text for p in got] == [p.text for p in unmarked(5)[1:]]
    assert all(p.speaker == "person" and p.speaker_confidence == 0.8 for p in got)
    assert len(person_pieces(AVATAR, "a-one", settings, min_confidence=0.8)) == 4
    assert person_pieces(AVATAR, "a-one", settings, min_confidence=0.9) == []
