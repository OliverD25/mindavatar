from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from mindavatar.core.label import LABEL

FORMAT_VERSION = 0
MAX_QUOTE_CHARS = 300

AVATAR_ID_PATTERN = r"^[a-z0-9][a-z0-9-]*$"
SOURCE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]*$"

AvatarId = Annotated[str, StringConstraints(pattern=AVATAR_ID_PATTERN)]
SourceId = Annotated[str, StringConstraints(pattern=SOURCE_ID_PATTERN)]
NonEmptyText = Annotated[str, StringConstraints(min_length=1)]
Seconds = Annotated[float, Field(ge=0)]

SourceKind = Literal["youtube", "earnings-call", "article", "book", "other"]
SourceRole = Literal["own-words", "about"]
DatePrecision = Literal["day", "month", "year"]
# Written sources have no times: pieces are numbered, and they never take a place of the talk limit.
NUMBERED_KINDS = ("earnings-call", "article")
TalkKind = Literal["keynote", "interview", "panel", "talk", "call", "written", "other"]
Rights = Literal["copyrighted", "public-domain"]
AvatarRights = Literal["recipe", "public-domain"]
FetchState = Literal["candidate", "accepted", "rejected", "fetched", "no-captions", "transcribed"]
FetchMethod = Literal["captions", "speech-to-text", "text"]
Speaker = Literal["person", "other", "unsure"]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Built(_Record):
    date: date
    model: str
    tool_version: str


class Counts(_Record):
    sources: int = Field(ge=0)
    statements: int = Field(ge=0)


class AvatarManifest(_Record):
    format_version: Literal[0]
    id: AvatarId
    name: NonEmptyText
    born: int | None = None
    died: int | None = None
    summary: NonEmptyText
    public_figure_note: NonEmptyText
    label: str
    rights: AvatarRights
    language: NonEmptyText
    licence: NonEmptyText = "CC-BY-4.0"
    built: Built | None = None
    counts: Counts | None = None
    talk_limit: int | None = Field(default=None, ge=1)
    weak_cosine: float | None = Field(default=None, gt=0, le=1)

    @field_validator("label")
    @classmethod
    def _label_is_fixed(cls, value: str) -> str:
        if value != LABEL:
            raise ValueError(f"label must be exactly: {LABEL}")
        return value


class Source(_Record):
    id: SourceId
    kind: SourceKind
    role: SourceRole
    title: NonEmptyText
    url: NonEmptyText
    date: date
    date_precision: DatePrecision
    publisher: str | None = None
    talk_kind: TalkKind
    duration_s: Seconds | None = None
    language: NonEmptyText
    rights: Rights


class Quote(_Record):
    id: NonEmptyText
    source_id: SourceId
    start_s: Seconds | None = None
    date: date
    text: Annotated[str, StringConstraints(min_length=1, max_length=MAX_QUOTE_CHARS)]
    topics: list[str] = []


class Score(_Record):
    format_version: Literal[0]
    date: date
    questions: int = Field(ge=0)
    score: float = Field(ge=0, le=1)
    method: NonEmptyText
    build: NonEmptyText


class Statement(_Record):
    id: NonEmptyText
    source_id: SourceId
    date: date
    start_s: Seconds | None = None
    end_s: Seconds | None = None
    text: NonEmptyText
    topics: list[str] = []
    talk_kind: TalkKind | None = None


class SourceMeta(Source):
    state: FetchState
    fetched_at: datetime | None = None
    method: FetchMethod | None = None
    upload_date: date | None = None


class TranscriptPiece(_Record):
    start_s: Seconds
    end_s: Seconds
    text: str
    speaker: Speaker
    speaker_confidence: float | None = Field(default=None, ge=0, le=1)


class MapTexts(_Record):
    beliefs: str
    mental_models: str
    style: str
    timeline: str


class SharedAvatar(_Record):
    manifest: AvatarManifest
    sources: list[Source]
    quotes: list[Quote]
    map: MapTexts
    score: Score | None = None
    statements: list[Statement] | None = None


class LocalSource(_Record):
    meta: SourceMeta
    transcript: list[TranscriptPiece]


class LocalAvatar(_Record):
    statements: list[Statement]
    sources: dict[str, LocalSource]
