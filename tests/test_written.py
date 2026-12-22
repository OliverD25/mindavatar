import json
import time
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

from helpers import AVATAR, make_avatar, run
from mindavatar.core.mindfile import Source
from mindavatar.readers.calls import store as calls_store
from mindavatar.readers.written.extract import find_written_date, read_article

PERSON = "Ada Example"


def words(tag: str, count: int) -> str:
    return " ".join(
        f"Our team {tag} shipped small tool number {i} in a small shed." for i in range(count)
    )


def article_html(
    meta: str = '<meta property="article:published_time" content="2024-05-07T08:00:00Z">',
) -> str:
    return f"""<html><head><title>On slow work | Example Blog</title>{meta}
<script>var d = "Jan 1, 1999";</script></head><body>
<nav><a href="/">Home</a> Menu Jan 2, 2001</nav>
<header><div class="site-logo">Example Blog</div></header>
<article><h1>On slow work</h1><p class="byline">By Ada Example</p>
<p>{words("a", 8)}</p><p>{words("b", 8)}</p>
<div class="related-posts"><p>Read next: ten other things about sheds and more words here</p></div>
<div id="comments"><p>Bob wrote: I disagree with all of this, he said loudly.</p></div>
</article><footer>Copyright 2024 Example Blog. All rights reserved. Terms.</footer></body></html>"""


def qa_html() -> str:
    return f"""<html><head><title>A talk with Ada | Example Press</title></head><body>
<article><h1>A talk with Ada</h1><p>Posted on June 4, 2024</p>
<p>Ada Example sat down with us in her shed.</p>
<p>Interviewer: What is your favourite tool and why do you keep it close?</p>
<p>Ada Example: {words("q", 8)}</p><p>{words("r", 4)}</p>
<p>Interviewer: And what about the next one that you build?</p>
<p>Ada Example: {words("s", 5)}</p></article><footer>Copyright</footer></body></html>"""


def _write(tmp_path: Path, name: str, text: str, url: str) -> str:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return f"{path}|{url}"


def test_main_text_drops_nav_footer_related_and_comments() -> None:
    page = read_article(article_html())
    text = "\n".join(page.paragraphs)
    assert page.title == "On slow work | Example Blog"
    assert (
        "Our team a shipped small tool number 0" in text
        and "Our team b shipped small tool number 7" in text
    )
    for gone in ("Menu", "Home", "Copyright", "Read next", "I disagree", "Example Blog", "1999"):
        assert gone not in text
    assert "On slow work" not in page.paragraphs  # the heading is the title, not his text


def test_date_comes_from_the_page_then_a_date_line_then_the_address() -> None:
    meta = find_written_date(read_article(article_html()))
    assert meta is not None and meta[0].isoformat() == "2024-05-07"
    assert meta[1] == "page published date"
    line = article_html(meta="").replace(
        '<p class="byline">', '<p>Published: 3 March 2023</p><p class="byline">'
    )
    found = find_written_date(read_article(line))
    assert found is not None and (found[0].isoformat(), found[1]) == ("2023-03-03", "date line")
    bare = article_html(meta="")
    url = find_written_date(read_article(bare), "https://example.org/2022/11/09/slow-work/")
    assert url is not None and url[0].isoformat() == "2022-11-09"
    assert find_written_date(read_article(bare), "https://example.org/slow-work") is None


def test_source_written_adds_a_dated_article_and_statements_use_it(tmp_path: Path) -> None:
    settings = make_avatar()
    item = _write(tmp_path, "a.html", article_html(), "https://example.org/slow-work")
    result, code = run("source written", {"avatar_id": AVATAR, "url": [item], "pause": 0})
    assert code == 0, result
    assert result.data["added"] == ["written-2024-05-07"]
    again, code = run("source written", {"avatar_id": AVATAR, "url": [item], "pause": 0})
    assert code == 0 and again.data["unchanged"] == ["written-2024-05-07"]

    shared = [
        Source.model_validate_json(line)
        for line in (settings.avatars_dir / AVATAR / "sources.jsonl").read_text().splitlines()
    ]
    one = shared[0]
    assert (one.kind, one.talk_kind, one.role) == ("article", "written", "own-words")
    assert one.url == "https://example.org/slow-work" and one.date.isoformat() == "2024-05-07"
    assert str(tmp_path) not in json.dumps([s.model_dump(mode="json") for s in shared])
    folder = settings.library_dir / AVATAR / "sources" / "written-2024-05-07"
    assert {p.name for p in folder.iterdir()} >= {
        "meta.json", "transcript.jsonl", "speakers.json", "quality.json", "page.raw",
    }  # fmt: skip

    built, code = run("statements build", {"avatar_id": AVATAR})
    assert code == 0, built
    assert built.data["sources_used"] == 1 and not built.data["skipped"], built.data
    rows = [
        json.loads(line)
        for line in (settings.library_dir / AVATAR / "statements.jsonl").read_text().splitlines()
    ]
    assert rows and all(r["talk_kind"] == "written" for r in rows)
    assert all("Copyright" not in r["text"] and "disagree" not in r["text"] for r in rows)


def test_qa_keeps_only_his_marked_answers(tmp_path: Path) -> None:
    settings = make_avatar()
    item = _write(tmp_path, "q.html", qa_html(), "https://example.org/talk-with-ada")
    result, code = run("source written", {"avatar_id": AVATAR, "url": [item], "pause": 0})
    assert code == 0, result
    assert result.data["added"] == ["written-2024-06-04"]
    folder = settings.library_dir / AVATAR / "sources" / "written-2024-06-04"
    pieces = [json.loads(line) for line in (folder / "transcript.jsonl").read_text().splitlines()]
    mine = " ".join(p["text"] for p in pieces if p["speaker"] == "person")
    assert (
        "Our team q shipped small tool number 0" in mine
        and "Our team s shipped small tool number 4" in mine
    )
    assert "favourite tool" not in mine and "sat down" not in mine and "next one" not in mine
    assert any(p["speaker"] == "other" for p in pieces)
    built, code = run("statements build", {"avatar_id": AVATAR})
    assert code == 0, built
    text = (settings.library_dir / AVATAR / "statements.jsonl").read_text()
    assert "favourite tool" not in text and "Our team q shipped small tool number 0" in text


def test_page_without_a_date_is_skipped_and_reported(tmp_path: Path) -> None:
    settings = make_avatar()
    item = _write(tmp_path, "n.html", article_html(meta=""), "https://example.org/undated")
    result, code = run("source written", {"avatar_id": AVATAR, "url": [item], "pause": 0})
    assert code == 0, result
    assert result.data["added"] == []
    assert result.data["skipped"] == [{"input": item, "reason": "no date found on the page"}]
    assert not (settings.library_dir / AVATAR / "sources").exists() or not list(
        (settings.library_dir / AVATAR / "sources").iterdir()
    )


def test_dry_run_writes_nothing(tmp_path: Path) -> None:
    settings = make_avatar()
    before = (settings.avatars_dir / AVATAR / "sources.jsonl").read_text()
    item = _write(tmp_path, "a.html", article_html(), "https://example.org/slow-work")
    result, code = run(
        "source written", {"avatar_id": AVATAR, "url": [item], "pause": 0}, dry_run=True
    )
    assert code == 0, result
    assert result.dry_run and result.data["added"] == ["written-2024-05-07"]
    assert (settings.avatars_dir / AVATAR / "sources.jsonl").read_text() == before
    assert not (settings.library_dir / AVATAR / "sources").exists() or not list(
        (settings.library_dir / AVATAR / "sources").iterdir()
    )


def test_a_short_stub_is_skipped(tmp_path: Path) -> None:
    make_avatar()
    stub = (
        "<html><head><title>Hi</title></head><body><article><p>Hello.</p></article></body></html>"
    )
    item = _write(
        tmp_path,
        "s.html",
        stub.replace(
            "<head>", '<head><meta property="article:published_time" content="2024-01-02">'
        ),
        "https://example.org/s",
    )
    result, code = run("source written", {"avatar_id": AVATAR, "url": [item], "pause": 0})
    assert code == 0, result
    assert result.data["added"] == [] and "under 40 words" in result.data["skipped"][0]["reason"]


def test_web_pages_are_fetched_with_a_pause_and_429_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    make_avatar()
    slept: list[float] = []
    monkeypatch.setattr(time, "sleep", slept.append)
    seen: list[str] = []

    def fake(url: str) -> str:
        seen.append(url)
        if url.endswith("/two"):
            raise urllib.error.HTTPError(url, 429, "Too Many Requests", Message(), None)
        return article_html()

    monkeypatch.setattr(calls_store, "fetch_text", fake)
    urls = ["https://example.org/one", "https://example.org/two", "https://example.org/three"]
    result, code = run("source written", {"avatar_id": AVATAR, "url": urls, "pause": 1.5})
    assert code == 0, result
    assert seen == urls[:2] and slept == [1.5]
    assert result.data["added"] == ["written-2024-05-07"]
    assert "too many requests" in result.data["skipped"][-1]["reason"]


def test_nothing_given_is_refused() -> None:
    make_avatar()
    _, code = run("source written", {"avatar_id": AVATAR})
    assert code != 0


def test_written_pieces_never_use_a_talk_limit_place() -> None:
    from mindavatar.core.beliefmap.inputs import StatementRow, limit_talks

    def source(sid: str, kind: str) -> Source:
        return Source.model_validate(
            {
                "id": sid, "kind": kind, "role": "own-words", "title": sid,
                "url": f"https://example.org/{sid}", "date": "2024-01-01",
                "date_precision": "day", "talk_kind": "written" if kind == "article" else "talk",
                "language": "en", "rights": "copyrighted",
            }
        )  # fmt: skip

    usable = {s.id: s for s in (source("t1", "youtube"), source("t2", "youtube"))}
    usable["w1"] = source("w1", "article")
    usable["w2"] = source("w2", "article")
    rows = [StatementRow(id=f"{s}-1", source_id=s, text="x") for s in usable]
    kept, left_out, _ = limit_talks(usable, rows, 1)
    assert {"w1", "w2"} <= set(kept) and len(kept) == 3 and left_out == 1


def test_page_furniture_and_class_named_sidebar_article_are_handled() -> None:
    body = f"<p>{words('z', 6)}</p><p>Categories:</p><p>Corporate</p><p>Related News</p>"
    html = (
        '<html><body><article class="post-with-sidebar"><p>Skip to content</p>'
        f"<p>March 10, 2026 by Ada Example</p>{body}</article></body></html>"
    )
    page = read_article(html)
    assert page.paragraphs == [words("z", 6)]
