import re
from datetime import date
from html.parser import HTMLParser

_SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "form", "template"}
_BREAK = {
    "p", "div", "br", "li", "ul", "ol", "tr", "table", "section", "article",
    "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "hr", "main",
}  # fmt: skip

_MONTHS = {
    name: number
    for number, names in enumerate(
        [
            ("january", "jan"),
            ("february", "feb"),
            ("march", "mar"),
            ("april", "apr"),
            ("may",),
            ("june", "jun"),
            ("july", "jul"),
            ("august", "aug"),
            ("september", "sept", "sep"),
            ("october", "oct"),
            ("november", "nov"),
            ("december", "dec"),
        ],
        start=1,
    )
    for name in names
}
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_MDY = re.compile(rf"\b({_MONTH})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I)
_DMY = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH})\.?,?\s+(\d{{4}})\b", re.I)
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
META_DATE = re.compile(
    r"(?:article:published_time|datePublished|og:published_time)[\"']?\s*(?:content=|:)\s*[\"'](\d{4}-\d{2}-\d{2})",
    re.I,
)
FIRST_CHARS = 3000  # a call date stands near the top; later dates are other events


class _Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.parts: list[str] = []
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
        elif tag in _SKIP:
            self._skip += 1
        if tag in _BREAK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag in _SKIP and self._skip:
            self._skip -= 1
        if tag in _BREAK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)


class Page:
    def __init__(self, title: str, text: str, meta_date: date | None) -> None:
        self.title = title
        self.text = text
        self.meta_date = meta_date


def looks_like_html(raw: str) -> bool:
    head = raw[:2000].lower()
    return "<html" in head or "<body" in head or "<!doctype" in head or "<p>" in head


def _lines(text: str) -> str:
    cleaned = (re.sub(r"[ \t\u00a0\u200b]+", " ", line).strip() for line in text.split("\n"))
    return "\n".join(line for line in cleaned if line)


def read_page(raw: str) -> Page:
    if not looks_like_html(raw):
        lines = _lines(raw.replace("\r\n", "\n"))
        return Page(lines.split("\n", 1)[0][:200] if lines else "", lines, None)
    reader = _Reader()
    reader.feed(raw)
    reader.close()
    found = META_DATE.search(raw)
    meta = safe_date(*map(int, found.group(1).split("-"))) if found else None
    return Page(" ".join(reader.title.split()), _lines("".join(reader.parts)), meta)


def safe_date(year: int, month: int, day: int) -> date | None:
    try:
        found = date(year, month, day)
    except ValueError:
        return None
    return found if 1990 <= year <= date.today().year else None


_PERIOD_WORDS = re.compile(r"(ended|ending|period|as of|through|fiscal)\W*(?:\w+\W+){0,2}$", re.I)
URL_DATE = re.compile(r"/(\d{4})/(\d{2})/(\d{2})/")
_LABEL = re.compile(r"(?mi)^(?:call )?date:?[ \t]*(?:\n[ \t]*)?(?P<rest>[^\n]{0,60})")


def first_date(text: str, *, skip_periods: bool = False) -> date | None:
    best: tuple[int, date] | None = None
    for pattern, order in ((_MDY, "mdy"), (_DMY, "dmy"), (_ISO, "iso")):
        for hit in pattern.finditer(text):
            if skip_periods and _PERIOD_WORDS.search(text[max(0, hit.start() - 40) : hit.start()]):
                continue
            a, b, c = hit.groups()
            if order == "mdy":
                found = safe_date(int(c), _MONTHS[a.lower()], int(b))
            elif order == "dmy":
                found = safe_date(int(c), _MONTHS[b.lower()], int(a))
            else:
                found = safe_date(int(a), int(b), int(c))
            if found is not None:
                if best is None or hit.start() < best[0]:
                    best = (hit.start(), found)
                break
    return best[1] if best else None


def find_call_date(page: Page, url: str | None = None) -> tuple[date, str] | None:
    """The date of the call, from the best place on the page that has one.

    Order: a "Date" label, the title, a date in the page address (transcript sites put the call
    day there; the published time is often the next day in UTC), the page's own published date,
    the top of the text. Dates after words like "quarter ended" are periods, not the call.
    """
    label = _LABEL.search(page.text[: FIRST_CHARS * 4])
    from_label = first_date(label.group("rest")) if label else None
    if from_label is not None:
        return from_label, "date label"
    from_title = first_date(page.title)
    if from_title is not None:
        return from_title, "title"
    in_address = URL_DATE.search(url or "")
    if in_address:
        found = safe_date(*map(int, in_address.groups()))
        if found is not None:
            return found, "page address"
    if page.meta_date is not None:
        return page.meta_date, "page published date"
    from_text = first_date(page.text[:FIRST_CHARS], skip_periods=True)
    if from_text is not None:
        return from_text, "text"
    return None
