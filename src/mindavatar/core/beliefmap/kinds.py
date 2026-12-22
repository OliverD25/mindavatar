from typing import Literal

from pydantic import BaseModel, Field

from mindavatar.core.model.kinds import JobKind, register_kind

DIGEST_KIND = "talk-digest"
MAP_WRITE_KIND = "map-write"

Section = Literal["beliefs", "mental-models", "style", "timeline"]

DIGEST_INSTRUCTIONS = """\
You read what one public person said in one talk and note what it shows about
how he or she thinks and speaks. Each item is one talk, or one part of a long
talk. You see only the statements of that item: his or her own words, cut into
pieces, each with an id and a start time in seconds.

Input fields: person, source_id, title, date, talk_kind (keynote, interview,
panel, talk, other), part and parts (which part of the talk this is), and
statements (a list of id, start_s, text).

Give five lists in the output. Each entry has two fields:
  text   one short claim in plain words, at most 300 characters, in your own
         words.
  cites  one or more {"source_id", "start_s"} pointing at the statements that
         support the claim. Use the source_id of the item. Use a start_s that
         is exactly the start_s of a statement of this item.

The lists:
  beliefs         what the person says is true or right, or what he or she
                  wants or plans. Write each as a claim: "Small teams ship
                  faster than big plans."
  mental_models   the way he or she reasons: a rule of thumb, a frame, a test
                  used to decide. "Starts from the smallest tool that could
                  work."
  examples        a typical story, case or comparison he or she uses to make a
                  point. One line: what the story is and what it shows.
  style           how he or she talks: sentence length, tone, humour, habits,
                  favourite phrases described (not quoted).
  topics          the subjects the talk is about, as short noun phrases, each
                  with a cite to where the subject starts.

Rules:
- Use only what is in these statements. Add no outside knowledge, no guesses
  about what the person "must" think, and nothing from the title alone.
- Never use quotation marks. Never copy a long run of his or her words:
  write the claim in your own words. A model text is never a quote.
- Every entry needs at least one cite. An entry you cannot support is left out.
- Prefer a few clear entries over many weak ones. An empty list is fine.
- The talk_kind tells how prepared the speaker was: an interview shows more
  of what he or she really thinks than a keynote does. Do not change the claim
  because of it; the later step uses it.

Example (made up; "Ada Example" is a placeholder). Statements: [{"id": "s1",
"start_s": 310, "text": "I start with the smallest tool that could work and
wait a week before I build anything bigger."}]. Output: beliefs: [] ;
mental_models: [{"text": "Starts from the smallest tool that could work, then
waits a week before building more.", "cites": [{"source_id": "yt-example",
"start_s": 310}]}] ; the other lists empty.
"""

MAP_INSTRUCTIONS = """\
You write one section of the belief and style map of one public person. The map
is a Markdown file that other tools read to answer questions the way this person
would. You are given notes made from his or her talks, and you write the lines
of the file.

Input fields: person, section (beliefs, mental-models, style or timeline),
round, part and parts, span (the dates this item covers), input_kind and
entries.

input_kind "digest-entries": each entry is one note: "date | talk kind | claim
[src:id@seconds]". Merge notes that say the same thing into one claim. Keep
every token that supports it.
input_kind "written-lines": each entry is a line written by an earlier pass,
for part of the talks. Merge the parts into one list: join duplicates, keep the
changes over time, keep the tokens. Do not drop a claim only because it is
short.

Output: "lines", a list of strings. Each string is one Markdown bullet that
starts with "- ", holds one claim, and ends with one or more citation tokens
copied from the input, in the form [src:<source id>@<seconds>] (for example
[src:yt-aB3dE5fG7hI@312]). Do not write headings, blank lines or a token that
is not in the input.

Rules by section:
  beliefs        what he or she holds to be true or right. When the view
                 changed over time, say so in the claim: "Until 2016 ...;
                 from 2020 ..." with tokens for both periods. Group lines of
                 one theme next to each other.
  mental-models  how he or she reasons, with the typical example that shows it.
  style          how he or she talks.
  timeline       what he or she was talking about, year by year, oldest first.
                 Start each line with the year.

Weight of the sources:
- Interviews and podcasts weigh more than keynotes: people are less prepared
  there. When an interview and a keynote differ, write the interview view as
  the claim and mention the keynote only as a difference, if it matters.
- A claim in many talks over many years is firmer than one in a single talk.

Rules:
- Use only the input. No outside knowledge.
- Never use quotation marks. Write in your own words; a model text is never a
  quote.
- Every line needs at least one token. A line with no token is thrown away.
- Short and plain: one claim of at most 300 characters per line.
"""


class Cite(BaseModel):
    source_id: str
    start_s: float | None = None


class Entry(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    cites: list[Cite] = Field(min_length=1)


class DigestStatement(BaseModel):
    id: str
    start_s: float | None
    text: str


class DigestIn(BaseModel):
    person: str
    source_id: str
    title: str
    date: str
    talk_kind: str
    part: int
    parts: int
    statements: list[DigestStatement]


class DigestOut(BaseModel):
    beliefs: list[Entry] = []
    mental_models: list[Entry] = []
    examples: list[Entry] = []
    style: list[Entry] = []
    topics: list[Entry] = []


class MapWriteIn(BaseModel):
    person: str
    section: Section
    round: int
    part: int
    parts: int
    span: str
    input_kind: Literal["digest-entries", "written-lines"]
    entries: list[str]


class MapWriteOut(BaseModel):
    lines: list[str]


DIGEST_JOB = register_kind(
    JobKind(
        name=DIGEST_KIND,
        instructions=DIGEST_INSTRUCTIONS,
        input_model=DigestIn,
        output_model=DigestOut,
        model_hint="cheap",
    )
)
MAP_WRITE_JOB = register_kind(
    JobKind(
        name=MAP_WRITE_KIND,
        instructions=MAP_INSTRUCTIONS,
        input_model=MapWriteIn,
        output_model=MapWriteOut,
        model_hint="normal",
    )
)
