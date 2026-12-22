import json
import random
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, NamedTuple, Protocol
from urllib.parse import quote, quote_plus

import yt_dlp
from pydantic import BaseModel, ConfigDict
from yt_dlp.networking import Request

from mindavatar.core.doctor import find_js_runtime
from mindavatar.core.sources import youtube_video_id

DESCRIPTION_LIMIT = 2000
WATCH_URL = "https://www.youtube.com/watch?v="
# YouTube's own "sort by upload date, videos only" search filter.
_BY_DATE_FILTER = "CAISAhAB"


class RateLimited(Exception):
    """YouTube asked us to slow down. The run must stop."""


class VideoUnavailable(Exception):
    """This one video cannot be read (private, deleted, region-locked, members-only)."""


class NoCaptions(Exception):
    """The video has no usable caption track (none in its own language, or none at all)."""


class ClientError(Exception):
    """Anything else that went wrong while talking to YouTube."""


class SearchHit(BaseModel):
    model_config = ConfigDict(frozen=True)

    video_id: str
    title: str | None = None
    channel: str | None = None
    duration_s: float | None = None


class VideoDetails(BaseModel):
    model_config = ConfigDict(frozen=True)

    video_id: str
    url: str
    title: str | None = None
    channel: str | None = None
    channel_id: str | None = None
    upload_date: str | None = None
    duration_s: float | None = None
    description: str | None = None
    view_count: int | None = None
    language: str | None = None
    manual_subtitle_languages: list[str] = []
    auto_caption_languages: list[str] = []
    live_status: str | None = None
    availability: str | None = None


class CaptionWord(BaseModel):
    model_config = ConfigDict(frozen=True)

    start_s: float
    end_s: float | None = None
    text: str


class CaptionLine(BaseModel):
    model_config = ConfigDict(frozen=True)

    start_s: float
    end_s: float
    text: str


class CaptionTrack(BaseModel):
    model_config = ConfigDict(frozen=True)

    video_id: str
    language: str
    origin: Literal["manual", "auto"]
    words: list[CaptionWord] = []
    lines: list[CaptionLine] = []
    raw: str


class CaptionChoice(NamedTuple):
    language: str
    origin: Literal["manual", "auto"]
    url: str


class YouTubeClient(Protocol):
    def search(self, query: str, limit: int, by_date: bool) -> list[SearchHit]: ...

    def channel_search(self, channel_url: str, query: str, limit: int) -> list[SearchHit]: ...

    def playlist(self, url: str, limit: int) -> list[SearchHit]: ...

    def details(self, video_id: str) -> VideoDetails: ...

    def captions(self, video_id: str) -> CaptionTrack: ...

    def download_audio(self, video_id: str, dest_dir: Path) -> Path: ...


class _StderrLogger:
    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        print(f"yt-dlp: {msg}", file=sys.stderr)

    def error(self, msg: str) -> None:
        print(f"yt-dlp: {msg}", file=sys.stderr)


# An audio-only stream of about 130 kbit/s or less is plenty for speech; never a video stream.
AUDIO_FORMAT = "bestaudio[abr<=140]/bestaudio"
_RATE_LIMIT_MARKERS = ("http error 429", "too many requests", "not a bot")
_UNAVAILABLE_MARKERS = (
    "private video",
    "video unavailable",
    "this video is not available",
    "this video has been removed",
    "this video is no longer available",
    "members-only",
    "members only",
    "join this channel",
    "available in your country",
    "blocked it in your country",
    "has been terminated",
    "confirm your age",
    "age-restricted",
    "copyright",
    "premieres in",
    "live event will begin",
)


def translate_error(err: Exception, *, video: bool) -> Exception:
    text = str(err)
    low = text.lower()
    if any(marker in low for marker in _RATE_LIMIT_MARKERS):
        return RateLimited(text)
    if video and any(marker in low for marker in _UNAVAILABLE_MARKERS):
        return VideoUnavailable(text)
    return ClientError(text)


def _iso_date(raw: Any) -> str | None:
    if isinstance(raw, str) and len(raw) == 8 and raw.isdigit():
        return f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    return None


def _number(raw: Any) -> float | None:
    return float(raw) if isinstance(raw, int | float) else None


def _text(raw: Any) -> str | None:
    return raw if isinstance(raw, str) and raw else None


def _languages(raw: Any, *, original_only: bool) -> list[str]:
    """Subtitle languages. Automatic captions list ~150 machine translations; keep the original."""
    if not isinstance(raw, dict):
        return []
    keys = [k for k in raw if isinstance(k, str) and k != "live_chat"]
    originals = [k.removesuffix("-orig") for k in keys if k.endswith("-orig")]
    return sorted(originals if original_only and originals else keys)


def _base(language: str) -> str:
    return language.split("-")[0].lower()


def _original_url(entries: Any) -> str | None:
    """The json3 address of a track that is not machine-translated (those carry 'tlang')."""
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("ext") != "json3":
            continue
        url = entry.get("url")
        if isinstance(url, str) and url and "tlang=" not in url:
            return url
    return None


def _usable(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    found: dict[str, str] = {}
    for key, entries in raw.items():
        url = _original_url(entries)
        if isinstance(key, str) and key != "live_chat" and url:
            found[key] = url
    return found


def _by_language(tracks: dict[str, str], language: str | None) -> str | None:
    wanted = _base(language or "en")
    exact = [k for k in tracks if k.lower() == (language or "en").lower()]
    close = [k for k in tracks if _base(k) == wanted]
    if exact or close:
        return (exact or close)[0]
    return next(iter(tracks), None) if language is None else None


def choose_caption(info: dict[str, Any]) -> CaptionChoice:
    """Pick the caption track to fetch; never a machine translation. Raises NoCaptions."""
    language = _text(info.get("language"))
    manual = _usable(info.get("subtitles"))
    key = _by_language(manual, language)
    if key is not None:
        return CaptionChoice(key, "manual", manual[key])
    auto = _usable(info.get("automatic_captions"))
    originals = {k.removesuffix("-orig"): u for k, u in auto.items() if k.endswith("-orig")}
    if originals:
        key = _by_language(originals, language)
        if key is not None:
            return CaptionChoice(key, "auto", originals[key])
    plain = {k: u for k, u in auto.items() if not k.endswith("-orig")}
    key = _by_language(plain, language) if language is not None else next(iter(plain), None)
    if key is not None:
        return CaptionChoice(key, "auto", plain[key])
    raise NoCaptions("the video has no caption track in its own language")


def _ms(raw: Any) -> float | None:
    return raw / 1000 if isinstance(raw, int | float) and not isinstance(raw, bool) else None


def _event_words(start: float, segs: list[Any]) -> list[CaptionWord]:
    # TV-style captions cut a word into two-letter segments, so a segment is not a word.
    # A word runs from one white space to the next and starts in the segment of its first letter.
    words: list[CaptionWord] = []
    current, begun = "", start

    def close() -> None:
        # Two words of one segment get different times, so a repeated word is not dropped as a copy.
        at = begun if not words or begun > words[-1].start_s else words[-1].start_s + 0.001
        words.append(CaptionWord(start_s=at, text=current))

    for seg in segs:
        if not isinstance(seg, dict) or not isinstance(seg.get("utf8"), str):
            continue
        offset = _ms(seg.get("tOffsetMs")) or 0.0
        for char in seg["utf8"]:
            if not char.isspace():
                if not current:
                    begun = start + offset
                current += char
            elif current:
                close()
                current = ""
    if current:
        close()
    return words


def track_from_json3(video_id: str, choice: CaptionChoice, raw: str) -> CaptionTrack:
    try:
        data = json.loads(raw)
    except ValueError as err:
        raise ClientError(f"the caption text of {video_id} is not JSON ({err})") from err
    events = data.get("events") if isinstance(data, dict) else None
    if not isinstance(events, list):
        raise ClientError(f"the caption text of {video_id} has no events")
    has_offsets = any(
        isinstance(seg, dict) and "tOffsetMs" in seg
        for event in events
        if isinstance(event, dict)
        for seg in event.get("segs") or []
    )
    words: list[CaptionWord] = []
    lines: list[CaptionLine] = []
    for event in events:
        start = _ms(event.get("tStartMs")) if isinstance(event, dict) else None
        segs = event.get("segs") if isinstance(event, dict) else None
        if start is None or not isinstance(segs, list):
            continue
        duration = _ms(event.get("dDurationMs")) or 0.0
        texts = [s["utf8"] for s in segs if isinstance(s, dict) and isinstance(s.get("utf8"), str)]
        text = "".join(texts).replace("\n", " ").strip()
        if not text:
            continue
        lines.append(CaptionLine(start_s=start, end_s=start + duration, text=text))
        if not has_offsets:
            continue
        words.extend(_event_words(start, segs))
    return CaptionTrack(
        video_id=video_id,
        language=choice.language,
        origin=choice.origin,
        words=words,
        lines=lines,
        raw=raw,
    )


def _hit(entry: Any) -> SearchHit | None:
    if not isinstance(entry, dict):
        return None
    video_id = entry.get("id")
    if not isinstance(video_id, str) or youtube_video_id(WATCH_URL + video_id) is None:
        return None
    return SearchHit(
        video_id=video_id,
        title=_text(entry.get("title")),
        channel=_text(entry.get("channel") or entry.get("uploader")),
        duration_s=_number(entry.get("duration")),
    )


def _details(info: dict[str, Any], video_id: str) -> VideoDetails:
    description = _text(info.get("description"))
    views = info.get("view_count")
    return VideoDetails(
        video_id=video_id,
        url=WATCH_URL + video_id,
        title=_text(info.get("title")),
        channel=_text(info.get("channel") or info.get("uploader")),
        channel_id=_text(info.get("channel_id")),
        upload_date=_iso_date(info.get("upload_date")),
        duration_s=_number(info.get("duration")),
        description=description[:DESCRIPTION_LIMIT] if description else None,
        view_count=views if isinstance(views, int) else None,
        language=_text(info.get("language")),
        manual_subtitle_languages=_languages(info.get("subtitles"), original_only=False),
        auto_caption_languages=_languages(info.get("automatic_captions"), original_only=True),
        live_status=_text(info.get("live_status")),
        availability=_text(info.get("availability")),
    )


class YtDlpClient:
    """The only place that uses yt-dlp. It reads search results, details and captions; the one
    media it ever downloads is an audio-only stream, for speech-to-text."""

    def __init__(
        self,
        pause_s: float = 4.0,
        jitter_s: float = 2.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._pause_s = pause_s
        self._jitter_s = jitter_s
        self._sleep = sleep
        self._first_request = True

    def _options(self, **extra: Any) -> dict[str, Any]:
        options: dict[str, Any] = {
            "skip_download": True,
            "quiet": True,
            "no_warnings": False,
            "logger": _StderrLogger(),
            "sleep_interval_requests": 1,
        }
        runtime = find_js_runtime()
        if runtime is not None:
            options["js_runtimes"] = {runtime.name: {"path": runtime.path}}
        return {**options, **extra}

    def _wait(self) -> None:
        if not self._first_request:
            self._sleep(self._pause_s + random.uniform(0, self._jitter_s))
        self._first_request = False

    def _extract(self, url: str, options: dict[str, Any], *, video: bool) -> dict[str, Any]:
        self._wait()
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(url, download=False)
        except Exception as err:
            raise translate_error(err, video=video) from err
        if not isinstance(info, dict):
            raise ClientError(f"YouTube returned nothing for {url}")
        return info

    def _listing(self, url: str, limit: int) -> list[SearchHit]:
        options = self._options(
            extract_flat="in_playlist", lazy_playlist=True, playlist_items=f"1:{limit}"
        )
        info = self._extract(url, options, video=False)
        hits: list[SearchHit] = []
        for entry in info.get("entries") or []:
            hit = _hit(entry)
            if hit is not None and hit.video_id not in {h.video_id for h in hits}:
                hits.append(hit)
        return hits[:limit]

    def search(self, query: str, limit: int, by_date: bool) -> list[SearchHit]:
        if by_date:
            url = f"https://www.youtube.com/results?search_query={quote_plus(query)}"
            return self._listing(f"{url}&sp={_BY_DATE_FILTER}", limit)
        return self._listing(f"ytsearch{limit}:{query}", limit)

    def channel_search(self, channel_url: str, query: str, limit: int) -> list[SearchHit]:
        return self._listing(f"{channel_url.rstrip('/')}/search?query={quote(query)}", limit)

    def playlist(self, url: str, limit: int) -> list[SearchHit]:
        return self._listing(url, limit)

    def details(self, video_id: str) -> VideoDetails:
        options = self._options(
            noplaylist=True,
            ignore_no_formats_error=True,
        )
        info = self._extract(WATCH_URL + video_id, options, video=True)
        return _details(info, video_id)

    def captions(self, video_id: str) -> CaptionTrack:
        options = self._options(noplaylist=True, ignore_no_formats_error=True)
        self._wait()
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(WATCH_URL + video_id, download=False)
                if not isinstance(info, dict):
                    raise ClientError(f"YouTube returned nothing for {video_id}")
                choice = choose_caption(info)
                self._wait()
                raw = ydl.urlopen(Request(choice.url)).read().decode("utf-8")
        except (NoCaptions, ClientError):
            raise
        except Exception as err:
            raise translate_error(err, video=True) from err
        return track_from_json3(video_id, choice, raw)

    def download_audio(self, video_id: str, dest_dir: Path) -> Path:
        """Download the audio-only stream as it is (no video, no re-encoding) to dest_dir."""
        dest_dir.mkdir(parents=True, exist_ok=True)
        options = self._options(
            noplaylist=True,
            skip_download=False,
            format=AUDIO_FORMAT,
            outtmpl=str(dest_dir / "%(id)s.%(ext)s"),
        )
        self._wait()
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(WATCH_URL + video_id, download=True)
        except Exception as err:
            raise translate_error(err, video=True) from err
        downloads = info.get("requested_downloads") if isinstance(info, dict) else None
        path = (
            downloads[0].get("filepath") if downloads and isinstance(downloads[0], dict) else None
        )
        if not isinstance(path, str) or not Path(path).is_file():
            raise ClientError(f"yt-dlp did not report an audio file for {video_id}")
        return Path(path)
