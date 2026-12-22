from datetime import date
from typing import Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator

from mindavatar.core.model.kinds import JobKind, register_kind

KIND_NAME = "talk-date"

INSTRUCTIONS = """\
You find out when a talk really happened. Each item is one YouTube video. The
date we have is the day it was uploaded. An old talk that was uploaded again
carries the wrong year. You see only the title, the description and the
upload date. You do not see the video.

Input fields: source_id, title, channel, upload_date (YYYY-MM-DD), description
(text from the video page, or null).

Give four fields in the output.

source_id: copy it from the input.

talk_date: the date of the talk as YYYY-MM-DD, or null.
  Give a date only when the title or the description shows that the talk
  happened at another time than the upload: an event name with a year
  ("Example Summit 2009"), a phrase like "in 2009" or "recorded March 2011", a
  conference edition with a known year, a dated press note. Otherwise null.
  Never guess. A year alone is not a reason to give a date: the upload year
  in a title is not news. When only the month or the year is known, write the
  first day of it (2009-03-01 or 2009-01-01) and say so in precision.

precision: "day", "month" or "year": how exact talk_date is. null when
talk_date is null.

evidence: one plain sentence, at most 160 characters, that names the words you
used. For null, say what was missing.

Rules:
- "Published", "uploaded", "premiered" and "streamed live" dates are upload
  dates. They are not a reason to give a date.
- The year of a copyright line or a channel name is not the date of the talk.
- A date in the future of the upload date is never right: give null.
- When two dates compete, and you cannot tell which is the talk, give null.

Examples (all made up; "Ada Example" is a placeholder name):
1. Title "Ada Example at Example Summit 2009", upload 2026-03-01, description
   null -> talk_date 2009-01-01, precision year, evidence "title names Example
   Summit 2009".
2. Title "Ada Example interview", upload 2026-03-01, description "Recorded on
   12 May 2011 at Sample University." -> talk_date 2011-05-12, precision day.
3. Title "Ada Example on chips", upload 2024-06-10, description "Subscribe for
   more!" -> null, evidence "no date or event in the text".
4. Title "Ada Example keynote 2024", upload 2024-06-10, description null ->
   null, evidence "the year equals the upload year; no earlier date shown".
"""


class DatesIn(BaseModel):
    source_id: str
    title: str
    channel: str | None
    upload_date: str
    description: str | None


class DatesOut(BaseModel):
    source_id: str
    talk_date: str | None
    precision: Literal["day", "month", "year"] | None
    evidence: str = Field(max_length=160)

    @field_validator("talk_date")
    @classmethod
    def _iso_day(cls, value: str | None) -> str | None:
        if value is not None:
            date.fromisoformat(value)
        return value

    @model_validator(mode="after")
    def _precision_goes_with_date(self) -> Self:
        if (self.talk_date is None) != (self.precision is None):
            raise ValueError("talk_date and precision are both given or both null")
        return self


DATES_KIND = register_kind(
    JobKind(
        name=KIND_NAME,
        instructions=INSTRUCTIONS,
        input_model=DatesIn,
        output_model=DatesOut,
        model_hint="cheap",
    )
)
