# Roadmap: MindAvatar

Project: MindAvatar
Current stage: 8: More avatars
Board: none
Updated: 2026-12-22

Stages are rough drafts: no tasks, no cards. A stage is planned in detail only
when the user says "plan stage N". See the projects-roadmap skill.

Version 1 is stages 1 to 6: a Jensen Huang avatar from all four kinds of
sources, with a fidelity score, time awareness, "apply to my problem", a
second avatar (Marcus Aurelius) and the council (decided 2026-12-15).

## Goal plans

None. `/roadmap-plan-next-goal` makes one.

## Stage 3: The belief map and the first answers

Status: done, 2026-12-16 (belief map built, verify passed)
Owner's input for planning (2026-12-15): podcasts weigh more than keynotes, because people are less prepared there (Joe Rogan, Lex Fridman, Dwarkesh Patel, All-In, BG2, How I Built This, A Bit Personal are must-have sources).
Size: L
Goal: The owner can ask the Jensen Huang avatar a question in Claude and get a sourced answer.
Owner input (2026-12-15): propose a small book reader in this stage, so the belief map gets facts and dates from "The Nvidia Way" (Tae Kim). His opinions still come only from his own words.
Scope:
- Statements: his turns cut into dated, linked pieces and indexed for search on this PC
- The belief and style map, written by Claude Code from the statements: principles, mental models, typical examples, way of speaking, changes over time
- `ask`: the sourced part with links to the minute, then the labelled guess
- Time awareness: "as of 2016", and "how did this view change"
- "Apply to my problem": the avatar reviews the user's plan with the person's mental models
- One Claude skill per avatar, made from the mind file
Done when:
- ✅ `mindavatar ask jensen-huang "<question>"` returns the sourced part with links that open the right minute and a ready brief; Claude writes the labelled guess from it (owner decision 2026-12-16) (2026-12-16, PRs #27-#29)
- ✅ A question outside his sources gets "no source", then a labelled guess (2026-12-16, PRs #27-#29)
- ✅ "As of 2016" uses only statements up to 2016 (2026-12-16, PRs #27-#29)
- ✅ The same works from Claude through the MCP connector and the skill (2026-12-16, PRs #27-#29)

## Stage 5: The other readers

Status: done 2026-12-16 (planned and built in the night run)
Size: M
Goal: The Jensen Huang avatar also knows his earnings calls, his written pieces and the facts from books about him.
Scope:
- NVIDIA earnings calls: his turns from the published transcripts, by quarter
- Written pieces by him: articles, letters and written interviews from the web
- Books about him: from files the owner puts in `_io`; used as facts only, never as his voice, never shared
  - First book in place (2026-12-15): "The Nvidia Way" by Tae Kim, `_io/books/jensen/`. Its quotes of Jensen Huang are second-hand: they may count as his words only when a talk or interview confirms them
- The score before and after, to see what each source adds
Done when:
- ✅ Each of the three readers has added sources to the Jensen Huang library with dates and links (calls 13, written 8, book 332 passages)
- ✅ A book passage can never appear as his quote (a test proves it) (tests/test_ask.py, tests/test_book_own.py)
- ✅ The fidelity score is measured again and recorded next to the old one (map-v1 34.18, map-v2 38.28)

## Stage 6: Marcus Aurelius and the council

Status: done 2026-12-16 (planned and built in the night run)
Size: M
Goal: The owner can put one question to a council of avatars and see where they agree and disagree. This finishes version 1.
Scope:
- A book reader for public-domain texts; the Marcus Aurelius avatar from "Meditations"
- The council: each avatar answers alone, then they challenge each other, then a neutral summary
- Council from the CLI and from Claude through the connector
Done when:
- ✅ `mindavatar council "<question>" --avatars jensen-huang,marcus-aurelius` returns each answer, the challenges and the summary (run 2026-12-16)
- ✅ The summary names at least the points of agreement, the points of disagreement and what each would do
- ✅ Every part still carries its sources and its labels

## Stage 7: Sharing and the public library

Status: done, 2026-12-22 (all four points met; the repository became public)
Size: L
Goal: Anyone can install a shared avatar or share their own, and only checked avatars get in.
Scope:
- The shared form "recipe and profile": source links, belief map, short quotes; the user's machine fetches the rest
- The share gate as one command (score, source list, label, no copyrighted full text, public figure)
- The library: where shared avatars live, how to install one, how to send one in
- The removal process for a person or their estate
- The repo becomes public: README, contribution guide, licences
- Before that: the owner's planning files (tasks, queue, stage plans) move to `_io`, and the git history is checked for anything private
Done when:
- ✅ `mindavatar avatar check <id>` passes for Marcus Aurelius (full text) and Jensen Huang (recipe) (met 2026-12-22: PR #54, #57; all four avatars pass)
- ✅ A second machine installs the Jensen Huang recipe and rebuilds a working avatar (met 2026-12-22: PRs #56, #61, docs/rebuild-test-2026-12-22.md)
- ✅ An avatar with a full copyrighted transcript inside is refused by the gate (met 2026-12-22: PR #54, tests/test_share_gate.py::test_full_text_is_refused)
- ✅ The removal steps are written and tested once (met 2026-12-22: PR #53, docs/removal.md, tests/test_removal.py)

## Stage 8: More avatars

Status: current (draft; its planning starts on the owner's words)
Size: L
Goal: The council has seven voices: Charlie Munger, Steve Jobs, Elon Musk, Jocko Willink and Gary Vaynerchuk join.
Scope:
- Charlie Munger: decades of talks and shareholder meetings
- Steve Jobs: interviews and keynotes from 1980 to 2011; a test of time awareness
- Elon Musk: a very large library; a test of speaker marking and of contradictions
- Jocko Willink: his own podcast (long, unscripted talk), books and talks on discipline and leadership (added by the owner, 2026-12-15)
- Gary Vaynerchuk: a very large YouTube and podcast library on business and marketing (added by the owner, 2026-12-15)
- What the builds teach goes back into the readers
- Does the belief map help the answers? Today a build without it scores the same (40.11 against 38.28, 2026-12-16); find a map that clearly helps (moved here from stage 4 by the owner, 2026-12-16)
Done when:
- Each of the five has a mind file with a fidelity score
- Each passes the share gate
- A seven-avatar council answers one question in a time the owner accepts

## Later, not planned

- A public site that lists avatars with their scores (needs outside users)
- Builds through an API key or a local model, for users without Claude Code (the neutral interface exists from stage 1)
- A voice for long-dead people (needs a change of the constitution, section 6)
- A contradictions finder: where a person changed their mind, and why
- A reading and watching list per avatar: the 10 sources that shape them most
- A hosted connector with a login, so an avatar works without a local install

## Finished stages

## Stage 4: The fidelity score

Status: done, 2026-12-16
Size: M
Goal: Each avatar has a measured number that says how close its answers are to the person's real answers.
Scope:
- Hold-out: about 10% of the interviews are hidden from the build
- The test: the interviewer's real questions go to the avatar; a judge compares each answer with the real one (position, reasoning, facts)
- A report per avatar, saved in the mind file, with date and number of questions
- A comparison of two builds, so a change can be judged
Done when:
- ✅ `mindavatar avatar score jensen-huang` gives a score from at least 100 hidden questions
- ✅ The same build scored twice differs by a small, known amount (2026-12-16: 34.18 then 31.64, 2.54 apart)
- ✅ A deliberately worse build (his dated statements removed, the map kept) gets a clearly lower score (2026-12-16: map-v3 40.4, map-v3-nostatements 28.25, 12 points apart against a run-to-run gap of 2.5; judged with the content rule of a private pull request; the worse build was changed by the owner from "map removed", task 4; the map question moved to stage 8)

## Stage 2: YouTube reader and the Jensen Huang library

Status: done, 2026-12-15
Size: L
Goal: Every public Jensen Huang talk on YouTube is on this PC as dated text, with his words marked apart from other speakers.
Scope:
- Finding the videos: search, channels, playlists; a review list before fetching; no duplicates of the same talk
- Captions first (free); local speech-to-text on the RTX 4090 for videos without usable captions
- Speaker marking: which turns are Jensen's, which are the interviewer's
- Date, event, and kind (keynote, interview, university talk) for each source
- Polite fetching that can stop and resume; partial runs never overwrite a full result
Done when:
- [x] The source list holds at least 200 Jensen Huang videos, each with a link, a date and a kind (met 2026-12-15: 352 videos, 414 hours; 347 after 5 copies were taken out)
- [x] At least 95% of them have a transcript with timestamps (met 2026-12-15: 336 of 347 have a good transcript, 96.8%)
- [x] A hand check of 20 random passages finds the speaker mark right in at least 18 (met 2026-12-15 by the owner's decision: the owner checked 11 of the 20 passages, all 11 right, and accepted the other 9 without a check)
- [x] A second run fetches only what is new (met 2026-12-15: 228 new videos found, captions fetched for the 32 new accepted talks only, report saved)
Links: stories US-002, US-003, US-004
Delivered: 375 Jensen Huang talks in the private library with dated transcripts (367 from captions, 8 by speech-to-text on the GPU), 3.65 million words, speaker marks on 374 talks (about 224 hours of his own words); finding, sorting in rounds, fetching, quality marks, speech-to-text, speaker marking and the run report as agent-first commands.

## Stage 1: Foundations and the mind file format
Status: done, 2026-12-15
Delivered: the `mindavatar` command and the MCP server made from one command list, the mind file format with its specification, `avatar verify` with 14 checks, the answer shape with the fixed label, the private library with an audit log, and a guard against committing fetched content. All four done-when points met (PR #1 to #9). (2026-12-16: map-v1 scored 34.18 of 100 on 118 questions)
