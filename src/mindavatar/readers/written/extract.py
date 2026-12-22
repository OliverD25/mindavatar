import re
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser

from mindavatar.readers.calls.page import (
    FIRST_CHARS,
    META_DATE,
    URL_DATE,
    first_date,
    looks_like_html,
    safe_date,
)
from mindavatar.readers.calls.turns import Turn, is_person

_SKIP_TAGS = {
    "script", "style", "noscript", "svg", "nav", "footer", "form", "template", "aside",
    "button", "select", "iframe", "figcaption",
}  # fmt: skip
_VOID = {"br", "hr", "img", "input", "meta", "link", "source", "wbr", "area", "base", "col"}
_BLOCKS = {
    "p", "div", "br", "li", "ul", "ol", "tr", "table", "section", "article", "main",
    "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "hr", "header", "dd", "dt",
}  # fmt: skip
# a block whose class or id says it is not the text of the piece
_JUNK = re.compile(
    r"comment|related|share|social|sidebar|footer|newsletter|subscribe|cookie|promo|"
    r"advert|breadcrumb|menu|recommend|author-bio|byline-meta|tags|more-stories|popup|modal",
    re.I,
)
MIN_BODY_WORDS = 40  # shorter than this is a stub or a menu, not a piece


class _Extractor(HTMLParser):
    """Collects the text three ways: inside <article>, inside <main>, and the whole body."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.h1 = ""
        self.published: str | None = None
        self.buffers: dict[str, list[str]] = {"article": [], "main": [], "body": []}
        self._open = {"article": 0, "main": 0}
        self._skip_tag: str | None = None
        self._skip_depth = 0
        self._in_title = False
        self._in_h1 = False

    def _emit(self, text: str) -> None:
        self.buffers["body"].append(text)
        for name, depth in self._open.items():
            if depth:
                self.buffers[name].append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "title":
            self._in_title = True
        if (
            tag == "time"
            and self.published is None
            and self._skip_tag is None
            and self._open["article"]
        ):
            stamp = values.get("datetime") or ""
            if re.match(r"\d{4}-\d{2}-\d{2}", stamp):
                self.published = stamp[:10]
        if self._skip_tag is not None:
            if tag == self._skip_tag and tag not in _VOID:
                self._skip_depth += 1
            return
        named = bool(_JUNK.search(f"{values.get('class')} {values.get('id')}"))
        junk = tag in _SKIP_TAGS or (named and tag not in ("article", "main", "body"))
        if junk and tag not in _VOID:
            self._skip_tag, self._skip_depth = tag, 1
            return
        if tag in self._open:
            self._open[tag] += 1
        if tag == "h1":
            self._in_h1 = True
        if tag in _BLOCKS:
            self._emit("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if self._skip_tag is not None:
            if tag == self._skip_tag:
                self._skip_depth -= 1
                if self._skip_depth == 0:
                    self._skip_tag = None
            return
        if tag in self._open and self._open[tag]:
            self._open[tag] -= 1
        if tag == "h1":
            self._in_h1 = False
        if tag in _BLOCKS:
            self._emit("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif self._skip_tag is None:
            if self._in_h1:
                self.h1 += data
            self._emit(data)


@dataclass
class Article:
    title: str
    paragraphs: list[str]
    published: date | None  # from the page's own markup; the body text is not read for this


def _paragraphs(parts: list[str]) -> list[str]:
    cleaned = (re.sub(r"[ \t ​]+", " ", line).strip() for line in "".join(parts).split("\n"))
    return [line for line in cleaned if line]


_NOISE = re.compile(
    r"(skip to content|share on .*|your browser does not support.*|related news|"
    r"(?:\w+ \d{1,2}, \d{4} )?by [A-Z][\w. ]{2,40})$",
    re.I,
)
_FOOTER_MARK = re.compile(r"(categories|tags|filed under|related (?:news|posts|articles)):?$", re.I)


def _tidy(paragraphs: list[str]) -> list[str]:
    """Drop page furniture lines; the first "Categories:" or "Tags:" line ends the text."""
    kept: list[str] = []
    for line in paragraphs:
        if _FOOTER_MARK.match(line) and kept:
            break
        if not _NOISE.match(line):
            kept.append(line)
    return kept


def _words(paragraphs: list[str]) -> int:
    return sum(len(p.split()) for p in paragraphs)


def read_article(raw: str) -> Article:
    """The main text of a page (article, else main, else body) without menus and footers."""
    if not looks_like_html(raw):
        lines = _paragraphs([raw.replace("\r\n", "\n")])
        return Article(lines[0][:200] if lines else "", lines, None)
    reader = _Extractor()
    reader.feed(raw)
    reader.close()
    chosen: list[str] = []
    for name in ("article", "main", "body"):
        found = _tidy(_paragraphs(reader.buffers[name]))
        if _words(found) >= MIN_BODY_WORDS or name == "body":
            chosen = found
            break
    title = " ".join((reader.h1 or reader.title).split())
    page_title = " ".join(reader.title.split())
    head = title.split("|")[0].strip()
    # the heading is the title, not part of what he wrote
    chosen = [p for p in chosen if " ".join(p.split()) not in (head, title, page_title)]
    hit = META_DATE.search(raw)
    stamp = hit.group(1) if hit else reader.published
    published = safe_date(*map(int, stamp.split("-"))) if stamp else None
    return Article(page_title or head, chosen, published)


_LABEL = re.compile(
    r"(?mi)^(?:published|posted|date|updated)\b[ \t]*(?:on|:)?[ \t]*(?P<rest>[^\n]{0,60})"
)


def find_written_date(article: Article, url: str | None = None) -> tuple[date, str] | None:
    """The date of a piece: the page's own published date, a date line, the address, the title,
    the top of the text. The first date near the top of the text is a last resort."""
    if article.published is not None:
        return article.published, "page published date"
    top = "\n".join(article.paragraphs)[: FIRST_CHARS * 2]
    label = _LABEL.search(top)
    from_label = first_date(label.group("rest")) if label else None
    if from_label is not None:
        return from_label, "date line"
    in_address = URL_DATE.search(url or "")
    if in_address:
        found = safe_date(*map(int, in_address.groups()))
        if found is not None:
            return found, "page address"
    from_title = first_date(article.title)
    if from_title is not None:
        return from_title, "title"
    from_text = first_date(top[:600], skip_periods=True)
    if from_text is not None:
        return from_text, "text"
    return None


_TOKEN = r"[A-Z][A-Za-z.'\u2019-]*"
_COLON = re.compile(rf"^(?P<name>{_TOKEN}(?: {_TOKEN}){{0,4}}):\s*(?P<rest>.*)$")
_DASH = re.compile(rf"^(?P<name>{_TOKEN}(?: {_TOKEN}){{0,4}}) (?:--|\u2013|\u2014|-) (?P<rest>.*)$")


def _label(line: str, person_name: str, aliases: tuple[str, ...]) -> tuple[str, str] | None:
    colon = _COLON.match(line)
    if colon:
        return colon.group("name"), colon.group("rest")
    dash = _DASH.match(line)  # a dash counts only after his own name: "Ada Example - text"
    if dash and is_person(dash.group("name"), person_name, aliases):
        return dash.group("name"), dash.group("rest")
    return None


def split_marked_answers(
    paragraphs: list[str], person_name: str, aliases: tuple[str, ...] = ()
) -> list[Turn] | None:
    """A written Q&A: lines that open with a speaker label ("Ada Example: ...", "Interviewer: ...").

    Returns the turns, or None when the page is not a Q&A (his name opens no line, or nobody
    else does). A line before the first label is dropped: it is an introduction, not an answer.
    """
    turns: list[Turn] = []
    for line in paragraphs:
        opened = _label(line, person_name, aliases)
        if opened is not None:
            turns.append(Turn(opened[0]))
            if opened[1]:
                turns[-1].paragraphs.append(opened[1])
        elif turns:
            turns[-1].paragraphs.append(line)
    speakers = {t.speaker for t in turns}
    mine = {s for s in speakers if is_person(s, person_name, aliases)}
    if not mine or speakers == mine:
        return None
    return turns
