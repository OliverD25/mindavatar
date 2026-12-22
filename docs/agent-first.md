# Agent-first

Agent-first: yes (since 2026-12-15)
CLI: `uv run mindavatar`
Describe: `mindavatar describe` / MCP tool `describe` (start here)
MCP: `uv run mindavatar mcp` (stdio)
Test data: a tiny made-up avatar in `tests/fixtures/` (set MINDAVATAR_AVATARS and MINDAVATAR_LIBRARY to its two folders)
Verify: `mindavatar avatar verify --avatar-id <id>`
Command registry: yes — the CLI and the MCP server are made from one list of commands, so they cannot differ
Audit log: <library>/_audit/<YYYY-MM>.jsonl, one line per changing command (not for dry runs)
Actor: the MINDAVATAR_ACTOR variable (agent:<session>, user:<name>, cron:<job>)

## Actions

Planned on 2026-12-15. The rows of stage 1 exist (marked "1, done"); each
other row becomes real in the stage named in the last column. Update this table in the same commit that
adds a command.

| Action | CLI | MCP tool | Risk | Dry-run | Undo | Stage |
|---|---|---|---|---|---|---|
| List the commands | `mindavatar describe` | `describe` | low | no need | no need | 1, done |
| List avatars | `mindavatar avatar list` | `avatar_list` | low | no need | no need | 1, done |
| Check an avatar's files | `mindavatar avatar verify` | `avatar_verify` | low | no need | no need | 1, done |
| Check the share gate: may this avatar enter the public library | `mindavatar avatar check` | `avatar_check` | low | no need | no need | 7, done |
| Create the private library | `mindavatar library init` | `library_init` | medium | yes | delete the new folder | 1, done |
| Show the library's state | `mindavatar library status` | `library_status` | low | no need | no need | 1, done |
| Check the machine's tools | `mindavatar doctor` | `doctor` | low | no need | no need | 2, done |
| Create an empty avatar | `mindavatar avatar create` | `avatar_create` | medium | yes | delete the two new folders | 2, done |
| Add a source | `mindavatar source add` | `source_add` | medium | yes | `source remove` | 2, done |
| List the sources of an avatar | `mindavatar source list` | `source_list` | low | no need | no need | 2, done |
| Set the state of a source | `mindavatar source mark` | `source_mark` | medium | yes | mark it back | 2, done |
| Remove a source | `mindavatar source remove` | `source_remove` | medium | yes | `source add` | 2, done |
| List the model job batches | `mindavatar job list` | `job_list` | low | no need | no need | 2, done |
| Show one batch with its instructions | `mindavatar job show` | `job_show` | low | no need | no need | 2, done |
| Get the next items of a batch | `mindavatar job next` | `job_next` | low | no need | no need | 2, done |
| Submit the results of a batch | `mindavatar job submit` | `job_submit` | medium | yes | no (results are append-only) | 2, done |
| Find a person's videos | `mindavatar source find` | `source_find` | medium | yes | delete the `find` folder | 2, done |
| Sort the found videos (`apply` writes at most `talk_limit` accepted talks, default 300, never removes any, lists the rest in `over_limit.txt`) | `mindavatar source sort` | `source_sort` | medium | yes | delete the `find/sort` folder; `source remove` for written sources | 2, done |
| Fetch the captions of accepted videos | `mindavatar source fetch` | `source_fetch` | medium | yes | delete the transcript files; `source mark` back to accepted | 2, done |
| Make the transcripts again from the saved caption files, with no fetch (after the caption reader changed) | `mindavatar source fetch --rebuild` | `source_fetch` with `rebuild` | medium | yes | the library's git history holds the old transcripts | 2, done |
| Mark each transcript good or poor | `mindavatar source quality` | `source_quality` | low | yes | delete the `quality.json` files | 2, done |
| Mark who speaks in each transcript piece (`--drop-items` skips waiting items of sources rejected after the batch was made) | `mindavatar source speakers` | `source_speakers` | medium | yes | fetch the transcript again; the marks are the only change | 2, done |
| Add earnings call transcripts (pages or saved files) as dated sources, with his turns marked; a page with no date is skipped; calls use no talk-limit place | `mindavatar source calls` | `source_calls` | medium | yes | `source mark --state rejected` (the files stay in the library) | 5, done |
| Add pieces written BY him (articles, letters, op-eds, written Q&A with his marked answers) from pages or saved files as dated sources of kind `article`, talk kind `written`; main text only; a page with no date is skipped; no talk-limit place | `mindavatar source written` | `source_written` | medium | yes | `source mark --state rejected` (the files stay in the library) | 5, done |
| Find the real date of each talk, not the upload date | `mindavatar source dates` | `source_dates` | medium | yes | the old date is kept as `upload_date` in `meta.json`; set `date` back by hand | 3 |
| Show random passages with their speaker marks | `mindavatar source sample` | `source_sample` | low | no need | no need | 2, done |
| List the talks that are uploads of one event; the belief map and the talk ranking keep one per group. With `--mark` (off by default) every copy is set to rejected with the reason "copy of <keeper id>", so `ask` and the search index stop returning it; a source already rejected is left alone | `mindavatar source copies [--mark]` | `source_copies` | medium (changes data only with `--mark`) | yes | `source mark --state <earlier state>` for each copy, the audit log lists them (the files stay in the library) | 3 |
| Report the state of an avatar's library in numbers | `mindavatar source report` | `source_report` | low | yes | delete the saved report files (only `--save` writes) | 2, done |
| Speech-to-text for videos with no or poor captions | `mindavatar source transcribe` | `source_transcribe` | medium | yes | the caption transcript is kept as `transcript.captions.jsonl` | 2, done |
| Add a book (EPUB) as a source of facts, cut into passages | `mindavatar book add` | `book_add` | medium | yes | delete the `books/<book id>` folder; `source remove` | 3 |
| Add a public-domain text by the person himself (Gutenberg), one source and one statement per numbered section | `mindavatar book own` | `book_own` | medium | yes | delete `library/<id>/own/<book id>`; `source remove` for each section | 6 |
| List the books of an avatar | `mindavatar book list` | `book_list` | low | no need | no need | 3 |
| Keep about 10% of the good interviews back for the stage 4 test | `mindavatar holdout pick` | `holdout_pick` | medium | yes | delete `avatars/<id>/holdout.json` (only before the map is built) | 3 |
| Cut the person's turns into dated statements | `mindavatar statements build` | `statements_build` | medium | yes | delete `statements.jsonl` and run it again | 3 |
| Build the belief and style map from the statements (the talk digests read only the best `talk_limit` talks; the count left out is reported), in steps with model job batches (`talk-digest`, `map-write`) | `mindavatar map build` | `map_build` | medium | yes | the old map files are copied to `library/<id>/map-build/previous/` before they are replaced | 3 |
| Build the search index of an avatar (words and meaning, statements and book passages) | `mindavatar index build` | `index_build` | low | yes | delete `library/<id>/index.sqlite`; build it again | 3 |
| Search the statements of an avatar, as of a year, interviews and podcasts first | `mindavatar search` | `search` | low | no need | no need | 3 |
| Ask one avatar: his statements with links, book facts, map lines and a brief for the guess (no guess written) | `mindavatar ask` | `ask` | low | no need | no need | 3 |
| Review a plan with his mental models: models, related statements, and a brief | `mindavatar apply` | `apply` | low | no need | no need | 3 |
| Put one question to a council of avatars: per avatar its sourced part, label and own sources (the same gathering as `ask`), and one brief for the calling model in three ordered steps (answers, challenges, neutral summary of agreement, disagreement and what each would do); no answer is written | `mindavatar council` | `council` | low | no need | no need | 6 |
| Write the project skill of one avatar (label, steps, rules, no statements) | `mindavatar avatar skill` | `avatar_skill` | low | yes | delete `.claude/skills/<id>/`; run it again | 3 |
| Make the hidden questions for the fidelity score from the hold-out talks, in steps with a model job batch (`qa-pairs`); the file stays in the local library | `mindavatar score questions` | `score_questions` | medium | yes | delete `library/<id>/score/questions.jsonl` and `questions-state.json`; run it again with `new` | 4 |
| Measure the fidelity score of one build, in three steps with model job batches (`score-answer`, `score-judge`): each hidden question through the `ask` brief with `as_of` the year of the talk, a judge comparing with the real answer, then `score.json` and `report.md` per build id in the local library, and for a full build the shared `avatars/<id>/score.json`; `no_map` makes the worse build | `mindavatar avatar score` | `avatar_score` | medium | yes | delete `library/<id>/score/runs/<build id>/`; restore `avatars/<id>/score.json` from git; run it again with `new` | 4 |
| Ask a council | `mindavatar council` | `council` | low | no need | no need | 6 |
| Write the speaker marks of the recipe (`avatars/<id>/speakers.jsonl`: ids, seconds and labels, no words) from the marked transcripts | `mindavatar avatar recipe` | `avatar_recipe` | medium | yes | restore the file from git, or delete it | 7, done |
| Rebuild an avatar's library part from its recipe on a machine that has nothing for it: register the sources, fetch the YouTube captions, apply `speakers.jsonl` by the middle of each piece, read earnings calls and written pieces again from their pages (2 s apart) and public-domain own books from Project Gutenberg (a copyrighted book is counted as `needs_own_copy`), then the quality check, statements and index; no model job, the map is used as it is; refuses a library that already holds the avatar; `limit` is a trial in `library/<id>/_rebuild-trial-*/` | `mindavatar avatar rebuild` | `avatar_rebuild` | medium | yes | delete `library/<id>/` on that machine | 7 |
| Run the share gate | `mindavatar avatar check` | `avatar_check` | low | no need | no need | 7 |
| Share an avatar to the library | `mindavatar avatar share` | `avatar_share` | high | yes | removal process | 7 |
| Remove a shared avatar on request (deletes `avatars/<id>`, adds a line to `avatars/REMOVED.md`, which `avatar create` obeys; the private library stays) | `mindavatar avatar remove` | `avatar_remove` | high | yes | no (only git history) | 7, done |

High-risk actions publish or remove something other people see. They go to
the owner first.
