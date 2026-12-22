# MindAvatar

Ask the people you want to learn from. MindAvatar builds an AI avatar of a
public figure, modern or historical, from what they said and wrote in
public: interviews, talks, calls, articles, books. You ask one avatar a
question, or put the question to a council of several.

> AI simulation from public sources. Not the real person. Not approved by
> them.

Every answer carries this label. No setting removes it.

## What an avatar is

An avatar is a folder of plain files in
[a documented format](docs/mind-file-format.md):

- the list of public sources, with links;
- a map of the person's beliefs, mental models and style;
- short quotes with links;
- a fidelity score.

The full transcripts are not shared. Your machine fetches the sources itself
and keeps them in a private local library.

An answer has two parts. "What they said" holds the person's own words, with
a link to the source (for a video, to the minute). "My reading of what they
would say" is a guess, and is labelled as one. Your own AI model writes the
answer. MindAvatar gives it the sources and the rules.

## Shared avatars

| Avatar | Id | Fidelity score (of 100) | Tested on |
|---|---|---|---|
| Jensen Huang | `jensen-huang` | 40.4 | 118 questions from hidden interviews |
| Jocko Willink | `jocko-willink` | 47.33 | 106 questions from hidden interviews |
| Gary Vaynerchuk | `gary-vaynerchuk` | 41.59 | 105 questions from hidden interviews |
| Marcus Aurelius | `marcus-aurelius` | 65.87 | 42 hidden book passages |

For the score, part of the sources is hidden from the build. A judge model
compares the avatar's answers with what the person really said or wrote.

The scores are not a quality claim. Do not rank the avatars by them. The
book-passage method differs from the interview method, and the hidden
interviews were not chosen by one rule for all avatars. Each
`avatars/<id>/score.json` names its method.

## Install

You need [uv](https://docs.astral.sh/uv/), and
[deno](https://deno.com) or Node 20 or newer (to read YouTube).

```
git clone <the address of this repository>
cd mindavatar
uv sync
uv run mindavatar doctor
```

The download is large. The first search also downloads an embedding model (a
model that turns text into numbers, so search can match by meaning), about
2 GB.

## Rebuild an avatar

`avatar rebuild <id>` fetches the captions and builds your local library
from the shared folder. It needs no model work.

```
uv run mindavatar avatar rebuild --avatar-id jensen-huang
```

This takes a while. If YouTube limits the requests, run it again later. It
goes on where it stopped. Videos that are gone are reported.

The same command rebuilds Marcus Aurelius: it fetches "Meditations" from
Project Gutenberg. Earnings calls and written pieces are read again from
their pages. A copyrighted book about a person is never fetched; you need
your own copy (`book add`).

## Ask

```
uv run mindavatar ask --avatar-id jensen-huang --question "How do you choose what not to do?"
uv run mindavatar ask --avatar-id jensen-huang --question "What is a GPU for?" --as-of 2016
uv run mindavatar council --avatars jensen-huang,jocko-willink --question "My team is tired. What now?"
```

These commands return sources and a brief. Give them to your AI model to
write the answer, or use the MCP door.

## The MCP door

Each command is also a tool of an MCP server (Model Context Protocol, the
way AI apps call tools). Copy [.mcp.json.example](.mcp.json.example) into
your app's MCP settings and put in the path of this folder. The server
starts with `uv run mindavatar mcp`.

`uv run mindavatar describe` lists all commands. In Claude Code, the skills
in `.claude/skills/` answer as Jensen Huang or run a council. `avatar skill`
writes a skill for another avatar.

## Rules

[The constitution](docs/constitution.md) holds the rules. In short: public
figures only, public sources only, text only, no invented quotes, and the
label on every answer. [How it works](docs/architecture.md) describes the
build. [The roadmap](docs/roadmap.md) holds the stages.

## Removal

A person, their estate or their representative can ask to remove a shared
avatar. See [docs/removal.md](docs/removal.md).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## Licences

- Code: [MIT](LICENSE).
- Shared avatar files in `avatars/`: [CC BY 4.0](avatars/LICENSE).

The licences do not cover the sources the links point to.
