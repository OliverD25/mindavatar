from pydantic import BaseModel, Field, model_validator

from mindavatar.core.mindfile.models import Speaker
from mindavatar.core.model.kinds import JobKind, register_kind

KIND_NAME = "speaker-mark"

INSTRUCTIONS = """\
You mark who is speaking in the transcript of one talk. The project builds an
avatar of one public person from what that person said. It may use only the
person's own words, so every piece of the transcript needs a mark.

Input fields: person (the name of the person we collect), title, channel,
talk_kind (keynote, interview, panel, talk or other), description (text from
the video page, or null), chunk_no and chunks_total (this chunk is one part of
a longer transcript), context_before (the last pieces of the chunk before this
one: read them for context, never mark them), pieces (the pieces to mark; each
has i, its number, and text).

Output: runs. A run is a stretch of consecutive pieces that has one mark.
Each run has from_i and to_i (the first and last piece number, both included),
speaker and confidence.

speaker:
  "person"  the person named in the input is speaking.
  "other"   someone else is speaking: a host, an interviewer, a panelist, a
            member of the audience, a narrator, or a video that is played.
  "unsure"  you cannot tell, or the piece mixes two speakers.

confidence: a number from 0 to 1. 0.9 or more when the clue is clear, about 0.7
when it is likely. When you would give less than 0.5, use "unsure".

The runs must cover every piece of this chunk exactly once, in order. The first
run starts at the first piece number in pieces. Each next run starts at the
number right after the end of the run before it. The last run ends at the last
piece number. No gap and no overlap. Never use a number from context_before.
Use as few runs as the text allows: one run for a long answer, not one run per
piece.

How to decide:
- Who the person is comes from the input fields only. Do not use what you know
  about the real world.
- Automatic captions have no punctuation and no speaker labels. Use what is
  said: names ("thank you Ada", "my guest today"), introductions, "I founded
  the company", questions and answers, and the turn-taking.
- In an interview the host asks short questions and the guest answers at
  length. A long answer is usually the guest. A short question is usually the
  host. Look at the title and the description: they often say who the guest is.
- A keynote is mostly the person. Hosts who introduce or thank the person,
  guests on stage and played videos are "other".
- A panel has several speakers. Mark the person only when the text or the turn
  before clearly says it is the person.
- A short reaction ("yeah", "right", "thank you") between two turns belongs to
  whoever is not holding the long turn, unless you cannot tell: then "unsure".
- When a piece mixes two speakers, mark it "unsure". Do not split a piece.
- When you cannot tell, say "unsure". Never guess. A wrong "person" puts words
  into the person's mouth; "unsure" costs nothing.

Examples (all made up; "Ada Example" is a placeholder name). Pieces are shown
as number: text.
1. person Ada Example, talk_kind interview.
   10: welcome to the show today my guest is Ada Example
   11: thank you Bo glad to be here
   12: so Ada how did you start building lathes
   13: well it began in my garage when I was twelve and I took apart
   14: my father's old machine and I could not put it back together
   -> run 10-10 other 0.9; run 11-11 person 0.9; run 12-12 other 0.9;
      run 13-14 person 0.85.
2. person Ada Example, talk_kind keynote.
   30: please welcome our next speaker Ada Example
   31: thank you everyone it is great to be at the summit
   32: today I want to talk about small machines
   -> run 30-30 other 0.95; run 31-32 person 0.95.
3. person Ada Example, talk_kind panel.
   50: I think the cost is the real problem
   51: I agree but the supply is the harder one
   -> run 50-51 unsure 0.3. (Nothing in the text says who speaks.)
"""


class SpeakerPiece(BaseModel):
    i: int
    text: str


class SpeakerIn(BaseModel):
    person: str
    title: str
    channel: str | None
    talk_kind: str
    description: str | None
    chunk_no: int
    chunks_total: int
    context_before: list[SpeakerPiece]
    pieces: list[SpeakerPiece]


class SpeakerRun(BaseModel):
    from_i: int
    to_i: int
    speaker: Speaker
    confidence: float = Field(ge=0, le=1)


class SpeakerOut(BaseModel):
    runs: list[SpeakerRun] = Field(min_length=1)

    @model_validator(mode="after")
    def _ordered_without_overlap(self) -> "SpeakerOut":
        before: int | None = None
        for run in self.runs:
            if run.from_i > run.to_i:
                raise ValueError(f"run {run.from_i}-{run.to_i} ends before it starts")
            if before is not None and run.from_i <= before:
                raise ValueError(
                    f"run {run.from_i}-{run.to_i} overlaps or comes before the run that ends at "
                    f"{before}; runs must be in order"
                )
            before = run.to_i
        return self


def cover_problem(out: SpeakerOut, first: int, last: int) -> str | None:
    """Why the runs do not cover pieces `first` to `last` (both included) exactly once."""
    expected = first
    for run in out.runs:
        if run.from_i != expected:
            return f"a run should start at piece {expected} but starts at {run.from_i}"
        expected = run.to_i + 1
    if expected != last + 1:
        return f"the runs end at piece {expected - 1}, the chunk ends at {last}"
    return None


SPEAKER_KIND = register_kind(
    JobKind(
        name=KIND_NAME,
        instructions=INSTRUCTIONS,
        input_model=SpeakerIn,
        output_model=SpeakerOut,
        model_hint="cheap",
    )
)
