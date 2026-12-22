# MindAvatar

AI avatars of public figures, modern and historical, built from what they
said and wrote in public. The user asks one avatar, or a council of them.
Open source: avatars can be shared.

Agent-first: yes (see docs/agent-first.md)

## Read first

- [docs/constitution.md](docs/constitution.md): the rules that do not
  change. When a plan and the constitution disagree, the constitution wins.
  Only the owner changes it.
- [docs/roadmap.md](docs/roadmap.md): the stages. Version 1 is stages 1-6.
- [docs/architecture.md](docs/architecture.md): how a build and an answer
  work, where data lives, the stack.

- The maintainer's planning files (tasks, the agents' task queue, stage
  plans) are not in this repository. They live in `../_io/planning/`, next
  to the checkout, and are never committed here.

## The rules agents break most easily

- **Never commit fetched content.** Transcripts, audio, book files and the
  search index are copyrighted or private. They live in the local library
  that git ignores. The repo becomes public later, and git history is
  forever. Check `git status` before every commit. The guard runs inside
  `uv run poe check` and as a pre-commit hook; a fresh clone turns the hook
  on with `uv run poe hooks`.
- **Every answer carries the label** "AI simulation from public sources.
  Not the real person. Not approved by them." No code path skips it.
- **Model text is never a quote.** Quotation marks only for the person's
  exact words with a link.
- **A small test run never writes over a full result.** Fetching and
  speech-to-text take hours. Partial runs write to their own paths.
- **No voice, no face.** Text only (constitution, section 6).
- **No paid service** without the owner's yes in the chat.
- **Commands register themselves.** A module named `*_commands.py` with a
  `register(registry)` function is found by itself. Never edit
  `core/describe.py` to add a command.
- **A long run starts through the venv's Python, not `uv run mindavatar`.**
  Use `.venv/Scripts/python.exe -c "from mindavatar.doors.cli import app; app()" <command>`.
  A run started with `uv run mindavatar` keeps `mindavatar.exe` open, and
  then `uv sync` fails in this checkout until the run ends (2026-12-15).
- **A test never names the full list of commands.** Compare with the
  registry instead. Tasks that add commands run in parallel, and a fixed
  list broke `main` on 2026-12-15 right after two correct merges.

## Stack

Python with `uv`. One core package, two thin doors: the CLI `mindavatar`
and the MCP server. SQLite for search. `yt-dlp` and `faster-whisper` for
sources. Build steps that need a model run through Claude Code on the
owner's subscription, behind a neutral interface.

Checks: `uv run poe check` (lint, types, tests). Run it before every commit.

