from typing import Literal

from pydantic import BaseModel, Field

from mindavatar.core.model.kinds import JobKind, register_kind

KIND_NAME = "youtube-candidate-sort"

INSTRUCTIONS = """\
You sort YouTube videos for a project that collects what one public person
said in public. Each item is one video found by a search. You see only its
title, channel, length and sometimes a description. You do not see the video.
Judge only from the fields given. When you cannot tell, say unclear.

Input fields: person (the person we collect), person_summary (one line on
who that person is, or null), title, channel, duration_s
(length in seconds, or null), description (text from the video page, or null
when it is not known yet).

Give four fields in the output.

speaks: does the person himself or herself speak in the video, for a real
share of it?
  "yes"      the title or channel clearly shows the person is the speaker or
             the main guest.
  "probably" the person is likely a speaker, but the fields do not prove it.
  "no"       the person is only talked about, or the speaker is someone else.
  "unclear"  the fields give no clue.

kind: "keynote" (a big stage talk), "interview" (one or two people talking),
"panel" (several speakers on one stage), "talk" (a lecture or a speech that is
not a keynote), "other" (anything else, or you cannot tell).

form: what the video is.
  "full"    a complete piece, as first published.
  "clip"    a short cut from a longer talk.
  "edit"    a supercut, a reaction, a commentary, a motivational edit or a
            video with an AI-made voice.
  "about"   a report about the person where he or she does not speak at length.
  "unclear" you cannot tell.

reason: one plain sentence, at most 120 characters, that names the clue you used.

Rules:
- A name in the title does not mean the person speaks. News reports,
  reactions, "top 10" lists and commentary use the name to get views.
- A channel of a conference, a broadcaster or a talk series makes "full" more
  likely. A channel of a fan, a clip farm or a commentator makes "clip" or
  "edit" more likely.
- Words like "highlights", "best moments", "reacts", "explained", "in 60
  seconds" and "supercut" point to "clip" or "edit".
- Do not guess from the length alone.
- Another person can have the same or a similar name, a nickname or the same
  short form (a first name plus an initial). Use person_summary: when the
  title, channel or description point to someone else (another job, country
  or language, another surname), say speaks "no" with a reason that names the
  other person. A show named with a short form is not proof that our person
  hosts it.

Examples (all made up; "Ada Example" is a placeholder name):
1. "Ada Example: Full Keynote at Example Summit 2019", channel "Example Summit",
   3400 s -> speaks yes, kind keynote, form full.
2. "Ada Example in conversation with Bo Sample | Full interview", channel
   "Sample Talks", 3100 s -> speaks yes, kind interview, form full.
3. "Ada Example answers one question about chips", channel "Example News Clips",
   95 s -> speaks probably, kind other, form clip.
4. "Ada Example best moments - 10 minute supercut", channel "Fan Reel",
   600 s -> speaks probably, kind other, form edit.
5. "Reaction: is Ada Example right about robots?", channel "Chair Talk Daily",
   1200 s -> speaks no, kind other, form edit.
6. "Example Corp results: what Ada Example said and what it means", channel
   "Money Desk News", 720 s -> speaks unclear, kind other, form about.
7. "Panel: the future of examples, with Ada Example and four others", channel
   "Example Summit", 2700 s -> speaks probably, kind panel, form full.
8. "Ada Example", channel "Example Archive", 2400 s, description null ->
   speaks unclear, kind other, form unclear, reason "the title gives no clue".
9. person_summary "Chip designer and company founder", title "Steady with
   Ada E | Episode 12 | a singer's talk show", description "Ada, the pop
   singer, talks with an actor" -> speaks no, kind interview, form full,
   reason "the host is another Ada, a pop singer, not the chip designer".
"""


class SortIn(BaseModel):
    person: str
    person_summary: str | None = None
    title: str
    channel: str | None
    duration_s: float | None
    description: str | None


class SortOut(BaseModel):
    speaks: Literal["yes", "probably", "no", "unclear"]
    kind: Literal["keynote", "interview", "panel", "talk", "other"]
    form: Literal["full", "clip", "edit", "about", "unclear"]
    reason: str = Field(max_length=120)


SORT_KIND = register_kind(
    JobKind(
        name=KIND_NAME,
        instructions=INSTRUCTIONS,
        input_model=SortIn,
        output_model=SortOut,
        model_hint="cheap",
    )
)
