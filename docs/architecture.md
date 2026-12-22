# How MindAvatar works

Written 2026-12-15, from the Q&A session. A short map for agents and
contributors. The rules are in [constitution.md](constitution.md); the order
of the work is in [roadmap.md](roadmap.md).

## The idea in one paragraph

An avatar is a **mind file**: a folder with the list of a person's public
sources, their statements cut into dated and linked pieces, and a written
map of their beliefs and style. To answer a question, MindAvatar finds the
statements that fit, and gives them, with the map and the answer rules, to
the user's own AI model. No model is trained (decided 2026-12-15: a trained
small model copies the style but invents facts and cannot show sources).

## The steps of a build

| Step | What it does | Runs on |
|---|---|---|
| 1. Find | Lists the person's public sources: videos, calls, articles, books. You review the list. | your machine |
| 2. Fetch | Gets the text: captions, published transcripts, web pages, book files from `_io`. | your machine |
| 3. Transcribe | Speech-to-text for audio without captions. | your machine, a GPU helps |
| 4. Mark speakers | Says which turns are the person's and which are someone else's. | your machine plus Claude Code |
| 5. Cut and date | Cuts the person's turns into statements, each with a date, a link and the minute. | your machine |
| 6. Index | Makes the statements searchable by words and by meaning. | your machine, SQLite |
| 7. Map | Reads all statements and writes the belief and style map. | Claude Code, cheap models |
| 8. Score | Tests the avatar on hidden interviews and saves the fidelity score. | Claude Code |

Steps 1 to 6 need no AI model service. Steps 7 and 8 use your own Claude
Code subscription, through one neutral interface, so
another model can be plugged in later.

## Asking

- `ask`: one avatar, one question. The answer has two parts: what they
  said, with links, then a labelled guess if the sources are silent.
- `ask --as-of 2016`: only statements up to that year.
- `apply`: the user gives a plan; the avatar reviews it with the person's
  mental models.
- `council`: several avatars. Each answers alone, then they challenge each
  other, then a neutral summary.

Through the MCP connector, MindAvatar does not write the answer itself. It
returns the statements, the map and the rules, and the user's model writes.
This is why running it costs nothing.

## Where things live

- **The repo**: code, the format specification, docs and
  shared avatars in their "recipe and profile" form.
- **The local library** (never in git): fetched transcripts, audio, book
  files, the search index. Default of 2026-12-15: a `library/` folder inside
  the repo folder that git ignores, with its own private git history, so
  hours of speech-to-text are committed and cannot be lost.
- **`_io`** (next to the repo): files you hand over, for example
  book files.

## The stack (defaults of 2026-12-15)

- Python, managed with `uv`. The fetch and speech-to-text tools are Python.
- `yt-dlp` for YouTube captions and audio; `faster-whisper` for
  speech-to-text on the GPU.
- SQLite for the index: full-text search plus a local embedding model
  (a model that turns text into numbers, so search can match by meaning).
- One core package; the CLI and the MCP server are thin doors on it
  (the agent-first rule).
