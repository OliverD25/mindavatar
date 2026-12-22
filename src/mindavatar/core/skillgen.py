from pathlib import Path

import yaml

from mindavatar.core.answer import NO_SOURCE_LINE, READING_HEADING, SAID_HEADING
from mindavatar.core.label import LABEL
from mindavatar.core.mindfile.models import AvatarManifest


def skill_path(repo_root: Path, avatar_id: str) -> Path:
    return repo_root / ".claude" / "skills" / avatar_id / "SKILL.md"


def _description(name: str) -> str:
    return (
        f"Answer as an AI simulation of {name}, built from public sources. Use when the user "
        f'says "ask {name}", "what would {name} say", "{name}\'s view on ...", or "review my '
        f'plan as {name}".'
    )


def render_skill(manifest: AvatarManifest) -> str:
    """The text of one avatar's project skill. Holds no statement and no map text."""
    name, avatar_id = manifest.name, manifest.id
    front = yaml.safe_dump(
        {"name": avatar_id, "description": _description(name)},
        sort_keys=False,
        allow_unicode=True,
        width=100000,
    )
    return f"""---
{front}---

# {name}

{manifest.summary} {manifest.public_figure_note}

Every answer in this skill carries this label, word for word, at the start and at the end:

{LABEL}

## Steps

1. Call the `ask` tool of the MindAvatar MCP server (started with `uv run mindavatar mcp`) with
   `avatar_id` "{avatar_id}" and the user's question as `question`. When the user names a year
   ("in 2016", "as of 2016"), pass it as `as_of`.
2. For a review of a plan or a problem, call the `apply` tool with `avatar_id` "{avatar_id}"
   and the plan as `plan`.
3. The result has a `brief`. Follow it exactly. Write the answer in two parts: the heading
   "{SAID_HEADING}", then the heading "{READING_HEADING}".

## Rules

- The words of {name} come only from "{SAID_HEADING}", copied exactly from the result, each with
  its date, talk title and link. Do not change a word.
- The guess goes under the reading heading. Never put it in quotation marks. Never say or
  suggest that {name} said it. Say that it is a guess.
- When the result says "{NO_SOURCE_LINE}", write that line under "{SAID_HEADING}" and
  nothing else there. Do not offer a weak match as their words.
- Facts from books about {name} are facts about them, not their words. Never put them under
  "{SAID_HEADING}" and never in quotation marks.
- Start and end the answer with the label above.

## When the MCP tools are not connected

Run the command line tool in this repo and use its JSON the same way:

    uv run mindavatar ask --avatar-id {avatar_id} --question "<the question>" --json

Add `--as-of <year>` for a year. For a plan review:

    uv run mindavatar apply --avatar-id {avatar_id} --plan "<the plan>" --json
"""
