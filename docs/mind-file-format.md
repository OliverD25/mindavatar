# The mind file format, version 0

A mind file is one avatar, stored as a folder of plain files.
This page is the specification. The code is in `src/mindavatar/core/mindfile/`.
A test reads the examples on this page and checks them with the code.
The person in every example, "Ada Example", is made up.

## General rules

- Format version: `0`. It is written as `format_version` in `avatar.yaml` and `score.json`.
- All text files are UTF-8 with LF line endings.
- Lists are JSON Lines: one JSON object per line, no commas between lines, no empty records.
- Unknown fields are an error.
- Avatar id: lower case letters, digits and dashes. It starts with a letter or digit. Example: `ada-example`.
- Source id: letters, digits, `_` and `-`. It starts with a letter or digit. Example: `yt-aB3dE5fG7hI`.
- Dates are ISO `YYYY-MM-DD`. Times inside a source are seconds from the start (`start_s`, `end_s`).
- The fixed label text is: `AI simulation from public sources. Not the real person. Not approved by them.`

## The two parts

An avatar has two parts.

- **The shared part** is in the repo, in `avatars/<id>/`. It may be published.
  It never holds copyrighted full text.
- **The local part** is in the library, in `library/<id>/`.
  The library is a separate private folder. It is never in this repo.

## What may be shared

- The shared part holds: links to sources, the map, short quotes, and the score.
- Full texts (transcripts, statements) stay in the local part.
- Full texts may sit in the shared part only when the avatar has `rights: public-domain`.
  Then `statements.jsonl` may be shared too.
- Fetched transcripts, audio and book files never go into this repo.

## The shared part

```
avatars/ada-example/
  avatar.yaml          required
  sources.jsonl        required
  quotes.jsonl         required
  map/beliefs.md       required
  map/mental-models.md required
  map/style.md         required
  map/timeline.md      required
  score.json           optional, absent until the avatar is scored
  statements.jsonl     optional, only when rights is public-domain
```

### avatar.yaml

The manifest. It says who the avatar is and under which rules it is shared.

| Field | Type | Meaning |
| --- | --- | --- |
| `format_version` | `0` | Must be `0`. |
| `id` | avatar id | Same as the folder name. |
| `name` | text | The person's name. |
| `born` | year, optional | Birth year. |
| `died` | year, optional | Year of death. |
| `summary` | text | One line about the person. |
| `public_figure_note` | text | One line: why this person is a public figure. |
| `label` | text | Must equal the fixed label text. |
| `rights` | `recipe` or `public-domain` | `recipe`: the texts are copyrighted and stay in the local library. `public-domain`: full texts may sit in the shared part. |
| `language` | text | Main language, for example `en`. |
| `licence` | text | Default `CC-BY-4.0`. |
| `built` | object, optional | `date`, `model`, `tool_version` of the last build. |
| `counts` | object, optional | `sources` and `statements`: how many there are. |
| `talk_limit` | whole number 1 or more, optional | At most this many talks are written as sources and read by the belief map. Default `300` when absent. Interviews and podcasts come first, then panels, then the rest; the years are spread, longer talks first. |

<!-- example: avatar.yaml -->
```yaml
format_version: 0
id: ada-example
name: Ada Example
born: 1970
summary: A made-up engineer who talks about small tools and slow work.
public_figure_note: Made-up person, used only to show the format.
label: AI simulation from public sources. Not the real person. Not approved by them.
rights: recipe
language: en
licence: CC-BY-4.0
built:
  date: 2026-12-15
  model: example-model
  tool_version: 0.0.1
counts:
  sources: 2
  statements: 3
talk_limit: 300
```

### sources.jsonl

The list of sources: links, not texts. One source per line.
It holds the sources whose state in the library is not `candidate` and not `rejected`: the real sources of the avatar.
A source that is only a candidate, or was rejected, lives in the library alone.

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | source id | For example `yt-<video id>`. |
| `kind` | `youtube`, `earnings-call`, `article`, `book`, `other` | What the source is. |
| `role` | `own-words` or `about` | `own-words`: the person speaks or writes. `about`: someone else writes about the person; use for facts only. |
| `title` | text | Title of the source. |
| `url` | text | Where to fetch it. A book (`kind: book`) has `file:<file name>`: the name only, never a folder path. |
| `date` | date | Date of the source. |
| `date_precision` | `day`, `month`, `year` | How exact `date` is. |
| `publisher` | text, optional | Channel or publisher. |
| `talk_kind` | `keynote`, `interview`, `panel`, `talk`, `call`, `written`, `other` | Kind of talk. |
| `duration_s` | seconds, optional | Length of audio or video. |
| `language` | text | Language of the source. |
| `rights` | `copyrighted` or `public-domain` | Copyright state of the text. |

<!-- example: sources.jsonl -->
```jsonl
{"id": "yt-aB3dE5fG7hI", "kind": "youtube", "role": "own-words", "title": "Small tools, slow work", "url": "https://example.org/video/aB3dE5fG7hI", "date": "2024-03-05", "date_precision": "day", "publisher": "Example Talks", "talk_kind": "keynote", "duration_s": 2400, "language": "en", "rights": "copyrighted"}
{"id": "art-slow-work", "kind": "article", "role": "own-words", "title": "On slow work", "url": "https://example.org/articles/slow-work", "date": "2023-11-01", "date_precision": "month", "talk_kind": "written", "language": "en", "rights": "copyrighted"}
```

### map files

The map is Markdown, written by the build. There are four files:
`map/beliefs.md`, `map/mental-models.md`, `map/style.md` and `map/timeline.md`.

A claim about what the person thinks must carry one or more citation tokens.

**Citation token grammar:**

```
token    = "[src:" source-id [ "@" seconds ] "]"
seconds  = one or more digits 0-9 (whole seconds)
```

- `[src:<source id>@<seconds>]` points into audio or video, at that second.
- `[src:<source id>]` points to a text source.
- A token with a bad shape is not a token. It is ignored by the code.
- The function `extract_citations(text)` in `mindavatar.core.mindfile` returns every token in a Markdown text.
- Checking that a claim has a token, and that the source exists, is the job of `avatar verify`. It is not part of loading.

<!-- example: map/beliefs.md -->
```markdown
# Beliefs

- Small tools beat big plans. [src:yt-aB3dE5fG7hI@312]
- Slow work is not lazy work. [src:art-slow-work] [src:yt-aB3dE5fG7hI@1260]
```

<!-- example: map/mental-models.md -->
```markdown
# Mental models

- She starts from the smallest tool that could work. [src:yt-aB3dE5fG7hI@640]
```

<!-- example: map/style.md -->
```markdown
# Style

- Short sentences. Plain words. [src:art-slow-work]
```

<!-- example: map/timeline.md -->
```markdown
# Timeline

- 2023: writes "On slow work". [src:art-slow-work]
- 2024: gives the keynote "Small tools, slow work". [src:yt-aB3dE5fG7hI@5]
```

### quotes.jsonl

Short exact quotes of the person. Each quote is at most 300 characters.
`text` is the person's exact words. Model text is never a quote.

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | text | Id of the quote. |
| `source_id` | source id | The source it comes from. |
| `start_s` | seconds, optional | Where it starts in audio or video. |
| `date` | date | Date of the source. |
| `text` | text, 1 to 300 characters | The exact words. |
| `topics` | list of text | Topics. |

<!-- example: quotes.jsonl -->
```jsonl
{"id": "q-001", "source_id": "yt-aB3dE5fG7hI", "start_s": 312, "date": "2024-03-05", "text": "Start with the smallest tool that could work.", "topics": ["tools", "planning"]}
{"id": "q-002", "source_id": "art-slow-work", "date": "2023-11-01", "text": "Slow is how I check my work.", "topics": ["work"]}
```

### score.json

The fidelity score. The file is absent until the avatar is scored. `avatar score` writes it
when it finishes a full build. A run with `no_map` or `no_statements` never writes it. When the file is missing, running
`avatar score` again on a finished full build writes it from the stored result.
`score` is 0 to 1: a score of 40.4 of 100 is written as `0.404`.

| Field | Type | Meaning |
| --- | --- | --- |
| `format_version` | `0` | Must be `0`. |
| `date` | date | Day of the scoring. |
| `questions` | whole number | How many questions were asked. |
| `score` | number, 0 to 1 | The result. |
| `method` | text | How the score was measured. |
| `build` | text | Id of the build that was scored. |

<!-- example: score.json -->
```json
{"format_version": 0, "date": "2026-12-15", "questions": 40, "score": 0.82, "method": "held-out questions, judged against the sources", "build": "build-2026-12-15-a"}
```

### statements.jsonl in the shared part

Only when `rights` is `public-domain`. The shape is the same as in the local part (see below).

## The local part

```
library/ada-example/
  statements.jsonl                     optional
  sources/<source id>/meta.json        required for each source folder
  sources/<source id>/transcript.jsonl optional
  books/<book id>/book.json            optional, one folder per book
  books/<book id>/passages.jsonl       optional
```

### statements.jsonl

The person's own words, cut into pieces. This holds full text, so it stays local
(unless `rights` is `public-domain`).

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | text | Id of the statement. |
| `source_id` | source id | The source it comes from. |
| `date` | date | Date of the source. |
| `start_s` | seconds, optional | Start in audio or video. Not set for text sources. |
| `end_s` | seconds, optional | End in audio or video. |
| `text` | text | The words. |
| `topics` | list of text | Topics. |
| `talk_kind` | `keynote`, `interview`, `panel`, `talk`, `call`, `written`, `other`; optional | Kind of the source, copied from it, so a step can weigh interviews above keynotes without a second lookup. Added in stage 3. |

`statements build` makes the file: consecutive pieces of the person are joined until another speaker, a gap of over 8 seconds or 150 words; statements under 8 words are dropped. The id is `<source id>-<start second>`. A test run on one source writes `statements.test-<source id>.jsonl` instead, never the full file.

<!-- example: statements.jsonl -->
```jsonl
{"id": "s-001", "source_id": "yt-aB3dE5fG7hI", "date": "2024-03-05", "start_s": 310, "end_s": 322, "text": "Start with the smallest tool that could work, and then wait a week.", "topics": ["tools"]}
{"id": "s-002", "source_id": "art-slow-work", "date": "2023-11-01", "text": "Slow is how I check my work.", "topics": ["work"]}
```

### holdout.json

Optional, in the shared part (`avatars/<id>/holdout.json`). Ids only, no text. It names the
talks kept back from every build step, so stage 4 can test the avatar on questions it never saw.
`holdout pick` writes it. It refuses to overwrite it unless `--replace` is given: changing the
hold-out after the map is built spoils the test.

| Field | Type | Meaning |
| --- | --- | --- |
| `format_version` | `0` | Format version. |
| `picked_at` | date | The day it was picked. |
| `seed` | integer | The seed of the pick; the same seed gives the same pick. |
| `share` | number | The share of the candidate talks that was kept back. |
| `source_ids` | list of source ids | The held-out sources. |

<!-- example: holdout.json -->
```json
{"format_version": 0, "picked_at": "2026-12-16", "seed": 20261216, "share": 0.1, "source_ids": ["yt-aB3dE5fG7hI"]}
```

### speakers.jsonl

Optional, in the shared part (`avatars/<id>/speakers.jsonl`). It holds who speaks when, as
seconds and labels, with no words. Marking speakers takes hours of model work. With this file,
another machine fetches the captions and applies the marks without a model.
`avatar recipe` writes it from the marked transcripts in the library. It has one line for each
source of `sources.jsonl` that has marks, held-out sources included (the score needs them).
A source without marks has no line. So do a rejected source and a source whose transcript
changed after the marking.

| Field | Type | Meaning |
| --- | --- | --- |
| `format_version` | `0` | Format version of the line. |
| `source_id` | source id | The source in `sources.jsonl`. |
| `ranges` | list of `[start_s, end_s, speaker]` | In time order. `speaker` is `person`, `other` or `unsure`. |

A range covers a run of consecutive pieces with the same speaker. To apply the marks to a
transcript, take the middle of each piece. The piece gets the speaker of the last range that
starts at or before that moment, if the moment is not after the end of that range. Else the
piece is `unsure`. The confidence of a mark is not kept.

`avatar rebuild` applies the file this way on a machine with an empty library. The
`speakers.json` it writes has the `batch_id` `recipe`.
Calls and written pieces have piece numbers instead of seconds, and the same rule applies to
them. A recipe with no YouTube talks (only sections of a public-domain book by the person)
needs no `speakers.jsonl`.

<!-- example: speakers.jsonl -->
```jsonl
{"format_version": 0, "source_id": "yt-aB3dE5fG7hI", "ranges": [[305.0, 310.5, "other"], [310.5, 322.0, "person"]]}
```

### `sources/<source id>/meta.json`

The source record from `sources.jsonl`, plus facts about the fetch.

All fields of a source (see `sources.jsonl`), and:

| Field | Type | Meaning |
| --- | --- | --- |
| `state` | `candidate`, `accepted`, `rejected`, `fetched`, `no-captions`, `transcribed` | Where the source is in the pipeline. |
| `fetched_at` | date and time, optional | When it was fetched. |
| `method` | `captions`, `speech-to-text`, `text`; optional | How the text was got. |
| `upload_date` | date, optional | The date the video was uploaded. Set only when `source dates apply` replaced `date` with the earlier real date of the talk; it keeps the old value. It stays in `meta.json` and is not in the shared `sources.jsonl`. |

<!-- example: meta.json -->
```json
{"id": "yt-aB3dE5fG7hI", "kind": "youtube", "role": "own-words", "title": "Small tools, slow work", "url": "https://example.org/video/aB3dE5fG7hI", "date": "2024-03-05", "date_precision": "day", "publisher": "Example Talks", "talk_kind": "keynote", "duration_s": 2400, "language": "en", "rights": "copyrighted", "state": "transcribed", "fetched_at": "2026-12-15T10:30:00Z", "method": "speech-to-text"}
```

### `sources/<source id>/transcript.jsonl`

The full transcript, in pieces. One piece per line.

| Field | Type | Meaning |
| --- | --- | --- |
| `start_s` | seconds | Start of the piece. |
| `end_s` | seconds | End of the piece. |
| `text` | text | The words. |
| `speaker` | `person`, `other`, `unsure` | Who speaks. |
| `speaker_confidence` | number, 0 to 1, optional | How sure the speaker label is. |

<!-- example: transcript.jsonl -->
```jsonl
{"start_s": 305.0, "end_s": 310.5, "text": "So what is the first step?", "speaker": "other", "speaker_confidence": 0.9}
{"start_s": 310.5, "end_s": 322.0, "text": "Start with the smallest tool that could work, and then wait a week.", "speaker": "person", "speaker_confidence": 0.95}
```

### `books/<book id>/book.json`

One book read by `mindavatar book add`. The book id is `book-` and a slug of the title
(lower case, Latin letters and digits, `-` between words, at most 60 characters). It is also
the id of the book's source, which has `kind: book`, `role: about`, `talk_kind: written`
and `rights: copyrighted`. The book file is read in place and never copied.

| Field | Type | Meaning |
| --- | --- | --- |
| `book_id` | text | The book id, the same as the folder name and the source id. |
| `title` | text | Title of the book. |
| `author` | text | Author of the book. |
| `date` | text | Publication date, `YYYY-MM-DD`. |
| `path` | text | Where the original file was on this machine. Local only. |
| `sha256` | text | Checksum of the original file. |
| `passage_count` | number | How many passages `passages.jsonl` has. |

<!-- example: book.json -->
```json
{"book_id": "book-small-tools", "title": "Small Tools", "author": "Bo Writer", "date": "2020-06-01", "path": "/home/me/books/small-tools.epub", "sha256": "0000000000000000000000000000000000000000000000000000000000000000", "passage_count": 120}
```

### `books/<book id>/passages.jsonl`

The text of the book in passages of about 150 to 300 words, in reading order.
A passage never crosses a chapter; the last passage of a chapter may be shorter.
This is the text of a copyrighted book, so it stays local.
A book is a source with role `about`: its passages give facts about the person.
They are never statements, never quotes and never "What they said".

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | text | `<book id>-p<position>`. |
| `book_id` | text | The book id. |
| `chapter` | text | The chapter title, or the chapter number when it has no heading. |
| `position` | number | 1, 2, 3 ... through the whole book. |
| `text` | text | The words of the passage. |

<!-- example: passages.jsonl -->
```jsonl
{"id": "book-small-tools-p1", "book_id": "book-small-tools", "chapter": "A slow start", "position": 1, "text": "Ada Example opened the shop in the spring."}
```

## The share gate

An avatar enters the public library only when `mindavatar avatar check --avatar-id <id>`
passes (constitution, section 7). It has five checks:

- `fidelity-score`: `score.json` is there, is valid and counts at least one question. There is no minimum score.
- `source-list`: `sources.jsonl` is not empty. Every source has an `http://` or `https://` link, or is a book with `file:<file name>`.
- `label`: `label` in `avatar.yaml` is exactly the fixed label text.
- `no-full-text`: see below.
- `public-figure`: `public_figure_note` is there and is not empty.

For `rights: recipe`, `no-full-text` asks for all of this:

- The folder holds only these files: `avatar.yaml`, `sources.jsonl`, `quotes.jsonl`, `score.json`, `holdout.json`, `speakers.jsonl` and the four map files.
- A quote has at most 50 words and a link (the link of its source). The quotes of one copyrighted source total at most 1500 characters.
- No single text value (or key) in the YAML, JSON and JSON Lines files has over 120 words. In `holdout.json` and `speakers.jsonl`, which hold ids and numbers, the limit is 3 words.
- `avatar.yaml` has at most 300 words in total, comments included.
- A map line has at most 300 characters. Citation tokens and the leading `date | kind |` do not count.
- In one map file, the lines without a citation hold at most 120 words together.

For `rights: public-domain`, full text is allowed, and `statements.jsonl` may be there. Every source in
`sources.jsonl` must then have `rights: public-domain`.

These limits catch a pasted transcript. They cannot catch text that was rewritten as many short
cited lines, so a person still reads a new avatar before it is accepted.

## Rules that `avatar verify` checks

The command `mindavatar avatar verify --avatar-id <id>` checks the rules below.
Each rule is one named check. A check passes, fails, or is skipped.
A failed check names the file, and the line where one applies.
"Skipped" means the check had nothing to look at. It is not a failure.

- `shared-loads`: the shared part loads. Every file is there and every record is valid.
- `folder-matches-id`: the folder name is the same as `id` in `avatar.yaml`.
- `label-is-fixed`: `label` in `avatar.yaml` is exactly the fixed label text.
- `quote-sources-exist`: the `source_id` of every quote is in `sources.jsonl`.
- `quote-sources-own-words`: every quote comes from a source with `role: own-words`.
- `map-citations-exist`: every citation token in the four map files points at a source id in `sources.jsonl`.
- `source-urls`: the `url` of every source starts with `http://` or `https://`. The one exception is a source with `kind: book`: its `url` is `file:` and a file name, with no folder.
- `statements-only-public-domain`: `statements.jsonl` is in the shared part only when `rights` is `public-domain`. Then the source of every statement is `public-domain` too.
- `copyrighted-quote-limit`: for each source with `rights: copyrighted`, all its quotes together are at most 1500 characters. This keeps copyrighted full text out of the shared part.
- `counts-match`: if `counts` is given, `counts.sources` equals the number of sources. Skipped when `counts` is missing.
- `local-loads`: the local part loads.
- `local-folders-match-meta`: each `sources/<id>` folder has the same name as the `id` in its `meta.json`. Its id is in the shared `sources.jsonl` unless its state is `candidate` or `rejected`. Every source in the shared `sources.jsonl` has a folder.
- `local-statements-sources`: the `source_id` of every statement is in `sources.jsonl`, and that source has `role: own-words`.
- `holdout-sources-exist`: when `holdout.json` is there, every id in it is in `sources.jsonl`, with no repeats. Not listed when there is no `holdout.json`.
- `quotes-in-statements`: every quote text is an exact part of some statement. White space is collapsed before the comparison.

The last four checks (`local-loads` to `quotes-in-statements`) are skipped when the avatar has no local part in the library.
They are also skipped when a part did not load, because there is nothing to compare.
