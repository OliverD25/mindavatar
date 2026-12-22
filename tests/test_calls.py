import json
import time
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

from helpers import AVATAR, make_avatar, run
from mindavatar.core.beliefmap.inputs import StatementRow, limit_talks
from mindavatar.core.mindfile import Source
from mindavatar.readers.calls import store
from mindavatar.readers.calls.page import find_call_date, read_page
from mindavatar.readers.calls.turns import is_person, split_turns, turns_to_pieces

PERSON = "Ada Example"

OPEN = (
    "Operator: Good afternoon, and welcome to the Example Tools quarterly call. "
    "Please go ahead, Ben."
)


def sentences(tag: str, count: int) -> str:
    return " ".join(
        f"Our team {tag} shipped small tool number {i} in a small shed." for i in range(count)
    )


def dash_html(date_line: str = "Mar 5, 2024 at 5:00 p.m. ET") -> str:
    return f"""<html><head><title>Example Tools Q1 2024 Call | The Fool</title>
<script>var x = "Jan 1, 1999";</script></head><body><nav>Menu Jan 2, 2001</nav>
<h1>Example Tools Q1 2024 Earnings Call</h1><p>{date_line}</p>
<h2>Contents:</h2><p>Prepared Remarks:</p>
<p>Operator</p><p>Good afternoon and welcome. [Operator instructions] Please go ahead.</p>
<p>Ben Other -- Head of Investor Relations</p><p>{sentences("b", 3)}</p>
<p>Ada Example -- Founder and Chief Executive Officer</p>
<p>{sentences("a", 12)}</p><p>{sentences("c", 4)}</p>
<p>Questions and Answers:</p>
<p>Operator</p><p>Our first question comes from Cy Analyst of Bank.</p>
<p>Cy Analyst -- Bank -- Analyst</p><p>Thanks for taking my question. How is the shed?</p>
<p>Ada Example -- Founder and Chief Executive Officer</p><p>{sentences("d", 6)}</p>
<p>Call participants:</p><p>Ada Example -- Founder and Chief Executive Officer</p>
<p>More EXT analysis</p></body></html>"""


def colon_text() -> str:
    return (
        "Example Tools Q2 2024 earnings call, held on 4 June 2024\n"
        f"{OPEN}\n"
        f"Ada Example, Chief Executive: {sentences('e', 8)}\n"
        "Cy Analyst: Thanks. How is the shed going?\n"
        f"Ada Example:\n{sentences('f', 5)}\n"
    )


def _date(raw: str, url: str | None = None) -> tuple[str, str] | None:
    found = find_call_date(read_page(raw), url)
    return None if found is None else (found[0].isoformat(), found[1])


def test_date_comes_from_title_then_text_then_meta() -> None:
    title = "<html><head><title>Call of 7 Feb 2024</title></head><body>Mar 5, 2024</body>"
    assert _date(title) == ("2024-02-07", "title")
    assert _date(dash_html()) == ("2024-03-05", "text")
    assert _date("<html><body><p>Held on Sept. 3rd, 2024 today</p></body></html>") == (
        "2024-09-03",
        "text",
    )
    meta = (
        '<html><head><meta property="article:published_time" content="2024-05-02T10:00">'
        "</head><body>No date here</body></html>"
    )
    assert _date(meta) == ("2024-05-02", "page published date")
    assert _date("<html><body>No date, only Q3 results</body></html>") is None
    assert _date(meta, "https://example.org/2024/05/01/ext-call") == ("2024-05-01", "page address")
    labelled = (
        '<html><head><meta property="article:published_time" content="2024-05-03T10:00"></head>'
        "<body><p>DATE</p><p>Wednesday, May 2, 2024 at 5 p.m. ET</p></body></html>"
    )
    assert _date(labelled) == ("2024-05-02", "date label")
    period = (
        "<html><body><p>Results for the quarter ended June 30, 2024. Call on Aug. 28, 2024.</p>"
    )
    assert _date(period) == ("2024-08-28", "text")


def test_scripts_and_nav_are_not_read() -> None:
    page = read_page(dash_html())
    assert "1999" not in page.text and "Menu" not in page.text


def test_dash_format_turns_and_marks() -> None:
    page = read_page(dash_html())
    turns = split_turns(page.text, PERSON)
    assert [t.speaker for t in turns] == [
        "Operator",
        "Ben Other",
        "Ada Example",
        "Operator",
        "Cy Analyst",
        "Ada Example",
    ]
    pieces = turns_to_pieces(turns, PERSON)
    marks = [p.speaker for p in pieces]
    assert "person" in marks and "other" in marks
    assert all("Ada Example --" not in p.text for p in pieces)
    assert not any("Operator instructions" in p.text for p in pieces)
    assert not any("More EXT" in p.text or "Call participants" in p.text for p in pieces)
    assert [p.start_s for p in pieces] == [float(i) for i in range(1, len(pieces) + 1)]
    first_person = next(p for p in pieces if p.speaker == "person")
    assert first_person.text.startswith("Our team a shipped")


def test_colon_format_with_title_and_name_on_its_own_line() -> None:
    turns = split_turns(read_page(colon_text()).text, PERSON)
    assert [t.speaker for t in turns] == ["Operator", "Ada Example", "Cy Analyst", "Ada Example"]
    assert turns[1].paragraphs[0].startswith("Our team e")
    assert turns[3].paragraphs[0].startswith("Our team f")


def test_is_person_matches_by_name() -> None:
    assert is_person("Ada Example", PERSON)
    assert is_person("Ada Example, CEO", PERSON)
    assert not is_person("Ada Other", PERSON)
    assert not is_person("Operator", PERSON)


def test_other_spelling_of_the_name_counts_as_the_person() -> None:
    assert not is_person("Ada Exemple", PERSON)
    assert is_person("Ada Exemple -- CEO", PERSON, ("Ada Exemple",))
    text = f"Operator\nHello.\nAda Exemple -- CEO\n{sentences('x', 5)}\n"
    pieces = turns_to_pieces(split_turns(text, PERSON, ("Ada Exemple",)), PERSON, ("Ada Exemple",))
    assert [p.speaker for p in pieces] == ["other", "person"]


def test_long_paragraph_is_cut_into_pieces_at_sentences() -> None:
    turns = split_turns(f"Ada Example -- CEO\n{sentences('z', 40)}\n", PERSON)
    pieces = turns_to_pieces(turns, PERSON)
    assert len(pieces) > 3
    assert all(len(p.text.split()) <= 90 for p in pieces)
    assert all(p.text.endswith(".") for p in pieces)


def _write(tmp_path: Path, name: str, text: str) -> str:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_source_calls_adds_dated_source_and_statements_use_it(tmp_path: Path) -> None:
    settings = make_avatar()
    one = _write(tmp_path, "q1.html", dash_html()) + "|https://example.org/q1"
    two = _write(tmp_path, "q2.txt", colon_text()) + "|https://example.org/q2"
    result, code = run("source calls", {"avatar_id": AVATAR, "url": [one], "pause": 0})
    assert code == 0, result
    assert result.data["added"] == ["call-2024-03-05"]
    result, code = run(
        "source calls",
        {"avatar_id": AVATAR, "list": _write(tmp_path, "list.txt", f"# calls\n{two}\n{one}\n")},
    )
    assert code == 0, result
    assert result.data["added"] == ["call-2024-06-04"]
    assert result.data["unchanged"] == ["call-2024-03-05"]

    shared = [
        Source.model_validate_json(line)
        for line in (settings.avatars_dir / AVATAR / "sources.jsonl").read_text().splitlines()
    ]
    first = next(s for s in shared if s.id == "call-2024-03-05")
    assert (first.kind, first.talk_kind, first.role) == ("earnings-call", "call", "own-words")
    assert first.date.isoformat() == "2024-03-05" and first.url == "https://example.org/q1"
    assert str(tmp_path) not in json.dumps([s.model_dump(mode="json") for s in shared])

    folder = settings.library_dir / AVATAR / "sources" / "call-2024-03-05"
    assert {p.name for p in folder.iterdir()} >= {
        "meta.json", "transcript.jsonl", "speakers.json", "quality.json", "page.raw",
    }  # fmt: skip

    built, code = run("statements build", {"avatar_id": AVATAR})
    assert code == 0, built
    assert built.data["sources_used"] == 2 and not built.data["skipped"]
    rows = [
        json.loads(line)
        for line in (settings.library_dir / AVATAR / "statements.jsonl").read_text().splitlines()
    ]
    assert rows and all(r["talk_kind"] == "call" for r in rows)
    assert all("Cy Analyst" not in r["text"] and "shed going" not in r["text"] for r in rows)
    assert {r["date"] for r in rows} == {"2024-03-05", "2024-06-04"}


def test_page_without_a_date_is_skipped_and_reported(tmp_path: Path) -> None:
    settings = make_avatar()
    page = _write(tmp_path, "nodate.txt", f"Ada Example -- CEO\n{sentences('n', 10)}\n")
    page += "|https://example.org/nodate"
    result, code = run("source calls", {"avatar_id": AVATAR, "url": [page], "pause": 0})
    assert code == 0, result
    assert result.data["added"] == []
    assert result.data["skipped"] == [{"input": page, "reason": "no call date found on the page"}]
    assert not (settings.library_dir / AVATAR / "sources").exists() or not list(
        (settings.library_dir / AVATAR / "sources").iterdir()
    )


def test_call_without_his_turns_is_skipped(tmp_path: Path) -> None:
    make_avatar()
    text = f"Call of June 4, 2024\nBen Other -- CFO\n{sentences('o', 10)}\n"
    result, code = run(
        "source calls",
        {"avatar_id": AVATAR, "url": [_write(tmp_path, "b.txt", text) + "|https://example.org/b"]},
    )
    assert code == 0, result
    assert result.data["added"] == []
    assert "no turns of Ada Example" in result.data["skipped"][0]["reason"]


def test_dry_run_writes_nothing(tmp_path: Path) -> None:
    settings = make_avatar()
    before = (settings.avatars_dir / AVATAR / "sources.jsonl").read_text()
    result, code = run(
        "source calls",
        {
            "avatar_id": AVATAR,
            "url": [_write(tmp_path, "q1.html", dash_html()) + "|https://example.org/q1"],
            "pause": 0,
        },
        dry_run=True,
    )
    assert code == 0, result
    assert result.dry_run
    assert result.data["added"] == ["call-2024-03-05"]
    assert (settings.avatars_dir / AVATAR / "sources.jsonl").read_text() == before
    assert not (settings.library_dir / AVATAR / "sources").exists() or not list(
        (settings.library_dir / AVATAR / "sources").iterdir()
    )


def test_web_pages_are_fetched_with_a_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    make_avatar()
    pages = {
        "https://example.org/a": dash_html(),
        "https://example.org/b": dash_html("Jun 4, 2024").replace("Mar 5, 2024", "Jun 4, 2024"),
    }
    asked: list[str] = []
    waited: list[float] = []

    def fake_fetch(url: str) -> str:
        asked.append(url)
        return pages[url]

    def fake_sleep(seconds: float) -> None:
        waited.append(seconds)

    monkeypatch.setattr(store, "fetch_text", fake_fetch)
    monkeypatch.setattr(time, "sleep", fake_sleep)
    result, code = run("source calls", {"avatar_id": AVATAR, "url": list(pages), "pause": 1.5})
    assert code == 0, result
    assert asked == list(pages)
    assert waited == [1.5]
    assert result.data["added"] == ["call-2024-03-05", "call-2024-06-04"]


def test_unreadable_input_is_skipped_not_fatal(tmp_path: Path) -> None:
    make_avatar()
    result, code = run(
        "source calls",
        {"avatar_id": AVATAR, "url": [str(tmp_path / "missing.html") + "|https://example.org/m"]},
    )
    assert code == 0, result
    assert result.data["skipped"][0]["reason"].startswith("not read")


def test_local_file_without_a_page_address_is_skipped(tmp_path: Path) -> None:
    make_avatar()
    result, code = run(
        "source calls", {"avatar_id": AVATAR, "url": [_write(tmp_path, "q.html", dash_html())]}
    )
    assert code == 0, result
    assert result.data["added"] == []
    assert "needs the address" in result.data["skipped"][0]["reason"]


def test_nothing_given_is_refused() -> None:
    make_avatar()
    _, code = run("source calls", {"avatar_id": AVATAR})
    assert code != 0


def test_calls_never_use_a_talk_limit_place() -> None:
    def source(sid: str, kind: str) -> Source:
        return Source.model_validate(
            {
                "id": sid, "kind": kind, "role": "own-words", "title": sid,
                "url": f"https://example.org/{sid}", "date": "2024-01-01",
                "date_precision": "day", "talk_kind": "call" if kind == "earnings-call" else "talk",
                "language": "en", "rights": "copyrighted",
            }
        )  # fmt: skip

    usable = {s.id: s for s in (source("t1", "youtube"), source("t2", "youtube"))}
    usable["c1"] = source("c1", "earnings-call")
    usable["c2"] = source("c2", "earnings-call")
    rows = [StatementRow(id=f"{s}-1", source_id=s, text="x") for s in usable]
    kept, left_out, _ = limit_talks(usable, rows, 1)
    assert {"c1", "c2"} <= set(kept) and len(kept) == 3
    assert left_out == 1


def test_too_many_requests_stops_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    make_avatar()
    asked: list[str] = []

    def busy(url: str) -> str:
        asked.append(url)
        raise urllib.error.HTTPError(url, 429, "Too Many Requests", Message(), None)

    monkeypatch.setattr(store, "fetch_text", busy)
    urls = ["https://example.org/a", "https://example.org/b"]
    result, code = run("source calls", {"avatar_id": AVATAR, "url": urls, "pause": 0})
    assert code == 0, result
    assert asked == urls[:1]
    assert result.data["skipped"][1]["reason"].startswith("not tried")
