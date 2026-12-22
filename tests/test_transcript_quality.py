import pytest

from mindavatar.core.mindfile import TranscriptPiece
from mindavatar.core.transcript_quality import QualityReport, measure
from quality_helpers import build, piece

TALK_S = 1800.0


def _poor(report: QualityReport, *words: str) -> None:
    assert report.mark == "poor"
    for word in words:
        assert any(word in reason for reason in report.reasons), report.reasons


def test_a_steady_talk_is_good() -> None:
    report = measure(build(180, 25), TALK_S, "en")
    assert report.mark == "good"
    assert report.reasons == []
    assert report.coverage == 1.0
    assert report.words_per_minute == 150


def test_a_slow_speaker_is_good() -> None:
    report = measure(build(120, 17), 1200, "en")
    assert report.mark == "good"
    assert 95 <= report.words_per_minute <= 105


def test_an_interview_with_short_pauses_is_good() -> None:
    pieces = build(225, 14, piece_s=6.0, gap_s=2.0)
    report = measure(pieces, 1800, "en")
    assert report.mark == "good"
    assert report.coverage is not None and 0.7 < report.coverage < 0.8
    assert report.largest_gap_s <= 2.1


def test_too_few_words() -> None:
    report = measure(build(10, 4, piece_s=6.0), 60, "en")
    _poor(report, "too few words")


def test_half_the_video_is_missing() -> None:
    report = measure(build(90, 25, gap_s=10.0), TALK_S, "en")
    assert report.coverage is not None and report.coverage < 0.55
    _poor(report, "covers only")
    assert len(report.reasons) == 1


def test_a_ten_minute_hole() -> None:
    first = build(60, 25)
    second = build(60, 25, start_s=1200.0, first_index=60)
    report = measure(first + second, TALK_S, "en")
    assert report.largest_gap_s == 600
    _poor(report, "hole of 600")
    assert len(report.reasons) == 1


def test_rolling_repeated_lines() -> None:
    base = build(60, 25)
    pieces = [
        TranscriptPiece(
            start_s=i * 10.0, end_s=i * 10.0 + 10, text=base[i // 3].text, speaker="person"
        )
        for i in range(180)
    ]
    report = measure(pieces, TALK_S, "en")
    assert report.repeat_share > 0.6
    _poor(report, "repeated lines")


def test_a_repeat_far_back_is_not_a_rolling_repeat() -> None:
    pieces = build(10, 25)
    pieces.append(piece(100, 110, pieces[0].text))
    assert measure(pieces, None, "en").repeat_share == 0


def test_mostly_music_tags() -> None:
    speech = build(90, 25, first_index=0)
    pieces = [
        piece(i * 10.0, i * 10.0 + 10, "[Music]" if i % 2 else "\u266a \u266a")
        if i % 2 or i % 4 == 0
        else speech[i // 2].model_copy(update={"start_s": i * 10.0, "end_s": i * 10.0 + 10})
        for i in range(180)
    ]
    report = measure(pieces, TALK_S, "en")
    assert report.noise_share > 0.5
    _poor(report, "tags")


def test_other_language_marked_as_english() -> None:
    text = "Це приклад тексту для перевірки мови"
    pieces = [piece(i * 10.0, i * 10.0 + 10, " ".join([text] * 4) + f" {i}") for i in range(180)]
    en = measure(pieces, TALK_S, "en")
    assert en.language_match is False
    _poor(en, "English")
    uk = measure(pieces, TALK_S, "uk")
    assert uk.language_match is None
    assert uk.mark == "good"


def test_text_far_too_dense() -> None:
    report = measure(build(180, 80), TALK_S, "en")
    assert report.words_per_minute > 280
    _poor(report, "too dense")


def test_text_far_too_thin() -> None:
    report = measure(build(180, 6), TALK_S, "en")
    _poor(report, "too slow")


def test_unknown_length_skips_coverage_and_gap_rules() -> None:
    pieces = build(60, 25) + build(60, 25, start_s=1200.0, first_index=60)
    report = measure(pieces, None, "en")
    assert report.coverage is None
    assert report.largest_gap_s == 600
    assert report.mark == "good"


def test_no_pieces_is_poor_without_dividing_by_zero() -> None:
    report = measure([], 600, "en")
    _poor(report, "too few words")


@pytest.mark.parametrize("language", ["en", "en-US", "EN"])
def test_english_codes_are_judged(language: str) -> None:
    assert measure(build(180, 25), TALK_S, language).language_match is True
