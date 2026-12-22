from typing import Any

import pytest
from pydantic import ValidationError

from mindavatar.core.answer import (
    READING_HEADING,
    SAID_HEADING,
    Answer,
    Reading,
    SaidPoint,
    SourceRef,
    UnbackedQuoteError,
    find_unbacked_quotes,
    render_text,
    require_backed_quotes,
    to_json_dict,
)
from mindavatar.core.label import LABEL

YT = "https://www.youtube.com/watch?v=abcDEF12345"
STATEMENTS = ["I think small teams ship better software than big ones, always."]


def ref(url: str = "https://example.org/talk", seconds: int | None = None) -> SourceRef:
    return SourceRef(source_id="s1", url=url, title="A Talk", date="2015-05-01", seconds=seconds)


def point(text: str = "She prefers small teams.", quotes: list[str] | None = None) -> SaidPoint:
    return SaidPoint(text=text, quotes=quotes or [], refs=[ref()])


def make(**kw: Any) -> Answer:
    data: dict[str, Any] = {
        "avatar_id": "ada-example",
        "avatar_name": "Ada Example",
        "question": "How big should a team be?",
        "said": [point()],
    }
    data.update(kw)
    return Answer(**data)


def sourced() -> Answer:
    return make()


def with_reading() -> Answer:
    return make(reading=Reading(text="Probably small.", basis=[point("Small is good.")]))


def no_source() -> Answer:
    return make(said=[], no_source=True)


ALL = [sourced, with_reading, no_source]


@pytest.mark.parametrize("build", ALL)
def test_label_in_json(build: Any) -> None:
    assert to_json_dict(build())["label"] == LABEL


@pytest.mark.parametrize("build", ALL)
def test_label_first_and_last_line(build: Any) -> None:
    lines = render_text(build()).split("\n")
    assert lines[0] == LABEL
    assert lines[-1] == LABEL


def test_other_label_rejected() -> None:
    with pytest.raises(ValidationError):
        make(label="nothing to see")


@pytest.mark.parametrize("build", ALL)
def test_model_copy_cannot_change_rendered_label(build: Any) -> None:
    tampered = build().model_copy(update={"label": "fake"})
    text = render_text(tampered)
    assert text.split("\n")[0] == LABEL
    assert text.split("\n")[-1] == LABEL
    assert "fake" not in text
    assert to_json_dict(tampered)["label"] == LABEL


def test_said_point_needs_refs() -> None:
    with pytest.raises(ValidationError):
        SaidPoint(text="x", refs=[])


def test_no_source_rules() -> None:
    with pytest.raises(ValidationError):
        make(said=[], no_source=False)
    with pytest.raises(ValidationError):
        make(no_source=True)
    assert no_source().reading is None


def test_unknown_fields_rejected() -> None:
    with pytest.raises(ValidationError):
        make(extra="x")


def test_headings_for_sourced_answer() -> None:
    text = render_text(sourced())
    assert SAID_HEADING in text.split("\n")
    assert READING_HEADING not in text
    assert "Source: A Talk (2015-05-01) https://example.org/talk" in text


def test_no_source_answer_text() -> None:
    text = render_text(no_source())
    assert "I have no source on this." in text
    assert READING_HEADING not in text


def test_reading_is_outside_said_section() -> None:
    text = render_text(with_reading())
    lines = text.split("\n")
    said_at = lines.index(SAID_HEADING)
    reading_at = lines.index(READING_HEADING)
    assert said_at < reading_at
    assert "Probably small." not in "\n".join(lines[said_at:reading_at])
    assert "Probably small." in "\n".join(lines[reading_at:])


def test_as_of_line_after_question() -> None:
    lines = render_text(make(as_of=2016)).split("\n")
    assert lines[lines.index("Question: How big should a team be?") + 1] == "As of 2016."
    assert "As of" not in render_text(sourced())


def test_exact_quotes_rendered_in_quotation_marks() -> None:
    answer = make(said=[point(quotes=["small teams ship"])])
    assert '"small teams ship"' in render_text(answer)


def test_exact_quote_passes() -> None:
    answer = make(said=[point(quotes=["small teams ship better software"])])
    assert find_unbacked_quotes(answer, STATEMENTS) == []
    require_backed_quotes(answer, STATEMENTS)


def test_changed_quote_fails() -> None:
    answer = make(said=[point(quotes=["small teams ship worse software"])])
    assert find_unbacked_quotes(answer, STATEMENTS) == ["small teams ship worse software"]
    with pytest.raises(UnbackedQuoteError, match="worse"):
        require_backed_quotes(answer, STATEMENTS)


def test_whitespace_differences_pass() -> None:
    answer = make(said=[point(quotes=["small  teams\nship better"])])
    assert find_unbacked_quotes(answer, ["x  small teams ship\tbetter y"]) == []


def test_quoted_sentence_in_text_must_be_backed() -> None:
    bad = make(said=[point('She said "big teams are always slow".')])
    assert find_unbacked_quotes(bad, STATEMENTS) == ["big teams are always slow"]
    good = make(said=[point('She said "small teams ship better software".')])
    assert find_unbacked_quotes(good, STATEMENTS) == []


def test_two_word_term_ignored() -> None:
    answer = make(said=[point('She built "Example Cloud" early.')])
    assert find_unbacked_quotes(answer, STATEMENTS) == []


def test_curly_quotes_handled() -> None:
    bad = make(said=[point("She said \u201cbig teams are always slow\u201d.")])
    assert find_unbacked_quotes(bad, STATEMENTS) == ["big teams are always slow"]
    good = make(said=[point("She said \u201csmall teams ship better\u201d.")])
    assert find_unbacked_quotes(good, STATEMENTS) == []


def test_reading_and_basis_text_are_checked() -> None:
    answer = make(
        reading=Reading(
            text='Likely "she would say no way".',
            basis=[point('Earlier: "teams should stay tiny".')],
        )
    )
    assert find_unbacked_quotes(answer, STATEMENTS) == [
        "teams should stay tiny",
        "she would say no way",
    ]


def test_link_youtube_watch_with_query() -> None:
    assert ref(YT, 90).link() == YT + "&t=90s"


def test_link_youtu_be_without_query() -> None:
    assert ref("https://youtu.be/abcDEF12345", 5).link() == "https://youtu.be/abcDEF12345?t=5s"


def test_link_youtu_be_with_query() -> None:
    url = "https://youtu.be/abcDEF12345?si=zz"
    assert ref(url, 5).link() == url + "&t=5s"


def test_link_non_youtube_unchanged() -> None:
    assert ref("https://example.org/talk", 90).link() == "https://example.org/talk"


def test_link_seconds_none_unchanged() -> None:
    assert ref(YT, None).link() == YT
