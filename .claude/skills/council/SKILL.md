---
name: council
description: Put one question to a council of avatars (for example Jensen Huang and Marcus Aurelius) and show where they agree and disagree. Use when the user says "ask the council", "council of ...", "what would X and Y say", or "compare X and Y on ...".
---

# Council

A council puts one question to two or more avatars. Every part is an AI simulation from public sources.
Each avatar part carries this label, word for word, at its start and its end:

AI simulation from public sources. Not the real person. Not approved by them.

## Steps

1. Call the `council` tool of the MindAvatar MCP server (started with `uv run mindavatar mcp`) with
   `question` and `avatars`, the avatar ids joined by commas ("jensen-huang,marcus-aurelius").
   When the user names a year ("as of 2016"), pass it as `as_of`.
2. The result has `parts` (one per avatar, each with its statements, links, map lines and label) and
   one `brief`. Follow the brief exactly. It has three ordered steps:
   1. The answers: one block per avatar, with its label, its exact words under "What they said", and
      under "My reading of what they would say (a guess, not their words)" a short guess in its voice.
   2. The challenges: each avatar answers the points the others made, only from its own sources.
   3. The summary, neutral, with three named parts: the points of agreement, the points of
      disagreement, and what each would do.
3. Write all three steps in this order. The command writes no answer itself.

## Rules

- Quotation marks only for the exact words in an avatar's "What they said", each with its date,
  talk or book title and link. Model text is never a quote.
- Each avatar part carries its own label and its own sources. One avatar's words are never shown as
  another's. Write each avatar only from its own part, never from another's part or from what you
  know of the person.
- An avatar marked NO SOURCE writes "I have no source on this." under "What they said" and nothing
  else there. Its guess stays short and marked as a guess.
- The summary is in your own voice, not an avatar's, and says it summarises guesses.
- Text only. No voice, no face.

## When the MCP tools are not connected

Run the command line tool in this repo and use its JSON the same way:

    uv run mindavatar council --question "<the question>" --avatars jensen-huang,marcus-aurelius --json

Add `--as-of <year>` for a year.
