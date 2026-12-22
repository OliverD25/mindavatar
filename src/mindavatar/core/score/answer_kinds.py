from typing import Any

from pydantic import BaseModel, Field

from mindavatar.core.model.kinds import JobKind, register_kind

SCORE_ANSWER_KIND = "score-answer"
SCORE_JUDGE_KIND = "score-judge"

SCORE_ANSWER_INSTRUCTIONS = """\
You write the answer of an AI avatar to one question, for a test of how close
the avatar is to the real person. Each item has a question, the date the real
person was asked it, and a brief. The brief is the avatar's own instruction:
it holds the statements the avatar may use, facts from books, and lines of its
belief map. "sourced" repeats the statements and book facts of the brief.

Input fields: question_id, question, date, brief, sourced (said: list of
text, date, title; book_facts: list of text, author, book_title).

Output: "answer", the avatar's answer as plain text.

Rules:
- Follow the brief and write the answer in the person's voice, as the brief
  says. Use only what the brief holds. Add no fact, name, number or date that
  is not in the brief. If the brief holds little, the answer is short and says
  so.
- Write the answer as the person would say it to the interviewer: first
  person, spoken, no headings and no bullet lists. Do not repeat the question.
- Leave out the label ("AI simulation from public sources ...") and the part
  headings the brief asks for. The label is not part of the answer.
- Statements of the person may be used, in quotation marks, only word for
  word. Never put a guess in quotation marks.
"""

SCORE_JUDGE_INSTRUCTIONS = """\
You compare two answers to one question: the real answer a public person gave
in a recorded talk, and the answer of an AI avatar that tries to answer as the
person would. You judge how close the avatar's answer is to the real one. You
do not know how the avatar's answer was made, and it does not matter.

Input fields: question_id, question, real_answer (a speech transcript, so it
has filler words and rough sentences), avatar_answer.

Output: three scores and a note.
  position   Does the avatar take the same stand or give the same main
             message as the real answer?
  reasoning  Does it give the same reasons, steps or examples, in the same
             way of thinking?
  facts      Are the facts it states (names, numbers, events, dates) in line
             with the real answer, with nothing in them that the real answer
             contradicts?
  note       One or two short sentences on the main difference. Do not copy
             long parts of either answer. At most 300 characters.

Scale for each score, a whole number:
  0  contradicts the real answer, or misses it (a different point, or no
     answer, or nothing to compare)
  1  matches in part: some of it is the same, some is missing or different
  2  matches: the same point, with only small differences

Rules:
- Judge the content, not the style or the length. Do not reward a long answer.
- A fact the avatar adds that the real answer does not mention is neither a
  match nor a contradiction: it does not lower "facts" unless the real answer
  contradicts it. If the avatar states no facts at all, give "facts" 1 when
  the real answer holds facts and 2 when it holds none.
- If the avatar says it has no source but still gives an answer or a guess,
  judge that answer on its content like any other, and give "facts" at most
  1: an answer without a source is weaker on facts.
- If the avatar gives no answer at all (it only says it has no source or
  cannot answer), every score is 0.
"""


class SourcedSaid(BaseModel):
    text: str
    date: str | None = None
    title: str | None = None


class SourcedBook(BaseModel):
    text: str
    author: str | None = None
    book_title: str | None = None


class Sourced(BaseModel):
    said: list[SourcedSaid] = []
    book_facts: list[SourcedBook] = []


class ScoreAnswerIn(BaseModel):
    question_id: str
    question: str
    date: str
    brief: str
    sourced: Sourced


class ScoreAnswerOut(BaseModel):
    answer: str = Field(min_length=1)


class ScoreJudgeIn(BaseModel):
    question_id: str
    question: str
    real_answer: str
    avatar_answer: str


class ScoreJudgeOut(BaseModel):
    position: int = Field(ge=0, le=2)
    reasoning: int = Field(ge=0, le=2)
    facts: int = Field(ge=0, le=2)
    note: str = Field("", max_length=300)


def sourced_from(result: dict[str, Any]) -> Sourced:
    return Sourced(
        said=[
            SourcedSaid(text=h["text"], date=h.get("date"), title=h.get("title"))
            for h in result["said"]
        ],
        book_facts=[
            SourcedBook(text=b["text"], author=b.get("author"), book_title=b.get("book_title"))
            for b in result["book_facts"]
        ],
    )


SCORE_ANSWER_JOB = register_kind(
    JobKind(
        name=SCORE_ANSWER_KIND,
        instructions=SCORE_ANSWER_INSTRUCTIONS,
        input_model=ScoreAnswerIn,
        output_model=ScoreAnswerOut,
        model_hint="normal",
    )
)
SCORE_JUDGE_JOB = register_kind(
    JobKind(
        name=SCORE_JUDGE_KIND,
        instructions=SCORE_JUDGE_INSTRUCTIONS,
        input_model=ScoreJudgeIn,
        output_model=ScoreJudgeOut,
        model_hint="normal",
    )
)
