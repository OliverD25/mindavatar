from typing import Literal

from pydantic import BaseModel, Field

from mindavatar.core.model.kinds import JobKind, register_kind

QA_PAIRS_KIND = "qa-pairs"

PairKind = Literal["opinion", "fact", "story", "other"]

QA_PAIRS_INSTRUCTIONS = """\
You find the real questions put to one public person in a recorded talk, and
mark where his or her answer to each one is. Each item is one talk, or one part
of a long talk. You see its text as numbered turns. A turn is a run of words by
one speaker, with its start and end time in seconds. The speaker label is the
person's name for the person, "Other" for someone else (usually the
interviewer) and "Unsure" when the speaker is not known.

Input fields: person, source_id, title, date, part and parts (which part of the
talk this is; parts can overlap a little), and turns (a list of n, speaker,
start_s, end_s, text).

Output: "pairs", a list. Each pair has:
  question        the question the interviewer put to the person, in the
                  interviewer's words. You may cut filler ("so, um, I wanted
                  to ask") and shorten a long lead-in, but keep the meaning
                  and the interviewer's own wording. At most 400 characters.
  q_start_s       the start_s of the turn where the question begins.
  answer_start_s  the start_s of the turn where the person's answer begins.
  answer_end_s    the end_s of the last turn of that answer.
  kind            "opinion" (what he or she thinks or believes), "fact" (a
                  fact about work, company, events or plans), "story" (the
                  answer is mostly a story or an example) or "other".

Rules:
- Take only a real question that someone else puts to the person and that the
  person answers at some length: about 40 words or more of his or her own
  words. Skip small talk, greetings, thanks, jokes, audience logistics, sound
  checks and questions the person only answers with a word or two.
- Times are copied from the turns exactly. The answer is named only by its
  times: do not write the answer out.
- Never invent a question. Never merge two questions into one. If the
  interviewer asks a follow-up, it is a pair of its own.
- An empty list is fine when the item holds no such question.

Example (made up; "Ada Example" is a placeholder). Turns: [{"n": 1,
"speaker": "Other", "start_s": 100.0, "end_s": 108.0, "text": "So, um, what
makes a small tool better than a big plan?"}, {"n": 2, "speaker": "Ada
Example", "start_s": 108.0, "end_s": 160.0, "text": "<about 80 words>"}].
Output: pairs: [{"question": "What makes a small tool better than a big
plan?", "q_start_s": 100.0, "answer_start_s": 108.0, "answer_end_s": 160.0,
"kind": "opinion"}].
"""


class Turn(BaseModel):
    n: int
    speaker: str
    start_s: float
    end_s: float
    text: str


class QaPairsIn(BaseModel):
    person: str
    source_id: str
    title: str
    date: str
    part: int
    parts: int
    turns: list[Turn]


class Pair(BaseModel):
    question: str = Field(min_length=1, max_length=400)
    q_start_s: float
    answer_start_s: float
    answer_end_s: float
    kind: PairKind


class QaPairsOut(BaseModel):
    pairs: list[Pair] = []


QA_PAIRS_JOB = register_kind(
    JobKind(
        name=QA_PAIRS_KIND,
        instructions=QA_PAIRS_INSTRUCTIONS,
        input_model=QaPairsIn,
        output_model=QaPairsOut,
        model_hint="cheap",
    )
)
