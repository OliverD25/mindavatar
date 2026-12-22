import posixpath
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import unquote
from xml.etree import ElementTree

CONTAINER = "META-INF/container.xml"
ENCRYPTION = "META-INF/encryption.xml"

_HTML_TYPES = ("application/xhtml+xml", "text/html")
_BLOCKS = frozenset(
    "p div li blockquote pre tr td th dd dt section article aside figcaption "
    "h1 h2 h3 h4 h5 h6 br hr ul ol table".split()
)
_HEADINGS = frozenset({"h1", "h2", "h3"})
_SKIPPED = frozenset({"script", "style", "head", "svg"})


class EpubError(Exception):
    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.hint = hint


@dataclass
class Chapter:
    title: str
    paragraphs: list[str] = field(default_factory=list)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.heading: str | None = None
        self.paragraphs: list[str] = []
        self._buffer: list[str] = []
        self._skip = 0
        self._in_heading: str | None = None
        self._heading_parts: list[str] = []

    def _flush(self) -> None:
        text = " ".join("".join(self._buffer).split())
        self._buffer = []
        if text:
            self.paragraphs.append(text)

    def handle_starttag(self, tag: str, attrs: object) -> None:
        if tag in _SKIPPED:
            self._skip += 1
        elif tag in _BLOCKS:
            self._flush()
            if tag in _HEADINGS and self.heading is None and self._in_heading is None:
                self._in_heading = tag
                self._heading_parts = []

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIPPED:
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCKS:
            if tag == self._in_heading:
                self.heading = " ".join("".join(self._heading_parts).split()) or None
                self._in_heading = None
                self._buffer = []  # the heading is the chapter title, not passage text
            else:
                self._flush()

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        self._buffer.append(data)
        if self._in_heading is not None:
            self._heading_parts.append(data)

    def close(self) -> None:
        super().close()
        self._flush()


def html_to_chapter(html: str, number: int) -> Chapter:
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    return Chapter(title=parser.heading or str(number), paragraphs=parser.paragraphs)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse_xml(data: bytes, name: str) -> ElementTree.Element:
    try:
        return ElementTree.fromstring(data)
    except ElementTree.ParseError as error:
        raise EpubError(f"{name} in the EPUB is not valid XML ({error})") from error


def _read(archive: zipfile.ZipFile, name: str) -> bytes:
    try:
        return archive.read(name)
    except KeyError as error:
        raise EpubError(f"the EPUB has no file '{name}'") from error


def _spine_files(archive: zipfile.ZipFile) -> list[str]:
    container = _parse_xml(_read(archive, CONTAINER), CONTAINER)
    rootfile = next((e for e in container.iter() if _local(e.tag) == "rootfile"), None)
    opf_path = rootfile.get("full-path") if rootfile is not None else None
    if not opf_path:
        raise EpubError(f"{CONTAINER} names no package file")
    package = _parse_xml(_read(archive, opf_path), opf_path)
    manifest: dict[str, tuple[str, str]] = {}
    spine: list[str] = []
    for element in package.iter():
        name = _local(element.tag)
        if name == "item" and element.get("id") and element.get("href"):
            manifest[element.get("id", "")] = (
                element.get("href", ""),
                element.get("media-type", ""),
            )
        elif name == "itemref" and element.get("idref"):
            spine.append(element.get("idref", ""))
    base = posixpath.dirname(opf_path)
    files: list[str] = []
    for idref in spine:
        href, media_type = manifest.get(idref, ("", ""))
        if href and media_type in _HTML_TYPES:
            files.append(posixpath.normpath(posixpath.join(base, unquote(href.split("#")[0]))))
    if not files:
        raise EpubError("the EPUB has no readable text in its reading order")
    return files


def read_epub(path: str) -> list[Chapter]:
    """The chapters of an EPUB in reading order. Raises EpubError for a file it must not read."""
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as error:
        raise EpubError(f"{path} cannot be opened as an EPUB ({error})") from error
    with archive:
        if ENCRYPTION in archive.namelist():
            raise EpubError(
                f"the EPUB has {ENCRYPTION}: it is copy-protected",
                hint="MindAvatar does not break copy protection; use a file without it",
            )
        chapters: list[Chapter] = []
        for name in _spine_files(archive):
            html = _read(archive, name).decode("utf-8", errors="replace")
            chapter = html_to_chapter(html, len(chapters) + 1)
            if chapter.paragraphs:
                chapters.append(chapter)
    if not chapters:
        raise EpubError("the EPUB has no text")
    return chapters
