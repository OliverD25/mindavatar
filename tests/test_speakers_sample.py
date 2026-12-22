from pathlib import Path

from helpers import AVATAR, make_avatar, run
from mindavatar.core.mindfile import TranscriptPiece
from mindavatar.core.settings import load_settings
from mindavatar.core.sources import url_key
from speaker_helpers import add_source, speakers, unmarked, work


def _marked(tmp_path: Path, **sources: list[TranscriptPiece]) -> None:
    settings = make_avatar()
    for sid, pieces in sources.items():
        add_source(settings, sid.replace("_", "-"), pieces)
    first, _ = speakers()
    work(tmp_path, first.data["batch_id"])
    _, code = speakers()
    assert code == 0


def sample(**params: object) -> dict[str, object]:
    result, code = run("source sample", {"avatar_id": AVATAR, **params})
    assert code == 0, result
    data: dict[str, object] = result.data
    return data


def test_same_seed_gives_same_passages(tmp_path: Path) -> None:
    _marked(tmp_path, a_one=unmarked(60), b_two=unmarked(30))
    one = sample(n=8, seed=5)
    assert one == sample(n=8, seed=5)
    assert one != sample(n=8, seed=6)
    assert len(one["passages"]) == 8  # type: ignore[arg-type]
    assert one["marked_sources"] == 2 and one["seed"] == 5
    passage = one["passages"][0]  # type: ignore[index]
    assert len(passage["pieces"]) == 3
    assert {"source_id", "title", "date", "link"} <= set(passage)
    assert {"start_s", "speaker", "confidence", "text"} <= set(passage["pieces"][0])


def test_an_unseeded_run_reports_its_seed_so_it_can_be_repeated(tmp_path: Path) -> None:
    _marked(tmp_path, a_one=unmarked(60))
    first = sample(n=5)
    assert sample(n=5, seed=first["seed"]) == first


def test_speaker_filter_looks_at_the_middle_piece(tmp_path: Path) -> None:
    _marked(tmp_path, a_one=unmarked(200))
    others = sample(n=50, speaker="other")
    assert others["passages_available"] == 2  # chunk starts 80 and 160 are other
    for passage in others["passages"]:  # type: ignore[attr-defined]
        assert passage["pieces"][1]["speaker"] == "other"
    persons = sample(n=500, speaker="person")
    assert len(persons["passages"]) == persons["passages_available"]  # type: ignore[arg-type]
    assert sample(speaker="unsure")["passages"] == []
    result, code = run("source sample", {"avatar_id": AVATAR, "speaker": "host"})
    assert code == 2 and not result.ok


def test_long_text_is_cut_and_the_link_goes_to_the_minute(tmp_path: Path) -> None:
    long = unmarked(10)
    long[4] = long[4].model_copy(update={"text": "word " * 200})
    _marked(tmp_path, a_one=long)
    data = sample(n=50)
    texts = [p["text"] for x in data["passages"] for p in x["pieces"]]  # type: ignore[attr-defined]
    assert max(len(t) for t in texts) == 300 and any(t.endswith("…") for t in texts)
    for passage in data["passages"]:  # type: ignore[attr-defined]
        seconds = int(passage["pieces"][0]["start_s"])
        assert passage["link"] == f"https://www.youtube.com/watch?v=a_oneXXXXXX&t={seconds}s"
    assert url_key(data["passages"][0]["link"]) == "youtube:a_oneXXXXXX"  # type: ignore[index]


def test_only_marked_sources_count_and_nothing_is_written(tmp_path: Path) -> None:
    _marked(tmp_path, a_one=unmarked(10))
    settings = load_settings()
    add_source(settings, "b-two", unmarked(10))
    assert sample(n=100)["marked_sources"] == 1
    assert not list((settings.library_dir / AVATAR).rglob("*sample*"))
