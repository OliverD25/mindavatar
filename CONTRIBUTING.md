# Contributing

Read [the constitution](docs/constitution.md) first. It wins over everything
on this page.

## Send in an avatar

Rules:

- **Public figures only.** A public role, and public talks or writing. Never
  a private person.
- **Public sources only.** Nothing leaked, private or stolen. Nothing behind
  a login or a paywall that you have no right to read.
- **Never commit fetched content.** Transcripts, audio, captions, book files
  and the search index stay in your local library.
- **Never add an avatar that is listed in `avatars/REMOVED.md`.**

Steps (run `uv run mindavatar <command> --help` for the options, and add
`--dry-run` to see what a command would change):

1. `avatar create`.
2. Collect sources: `source find`, `source sort`, `source fetch`,
   `source quality`, `source speakers`. Other readers: `source calls`,
   `source written`, `book add`, `book own`. Check the sorted list by hand.
   A person with the same name can get in.
3. `holdout pick`, before you build the map.
4. `statements build`, `index build`, `map build`.
5. `score questions`, then `avatar score`.
6. `avatar recipe`, so that others can rebuild it.
7. `avatar verify --avatar-id <id>` must pass.
8. `avatar check --avatar-id <id>` must pass all five checks.

Some steps write model jobs. An AI model does them
([docs/model-jobs.md](docs/model-jobs.md)).

## Pull request checklist

- [ ] The person is a public figure, and `public_figure_note` says why.
- [ ] All sources are public and have links.
- [ ] The folder `avatars/<id>/` holds only the files of the format.
- [ ] `avatar verify` passes.
- [ ] `avatar check` passes all five checks. Paste its output.
- [ ] `git status` shows no fetched content.
- [ ] You agree to publish the avatar files under
      [CC BY 4.0](avatars/LICENSE).

## Contribute code

```
uv sync
uv run poe hooks   # turn on the commit guard
uv run poe check   # lint, types, tests; must pass
```

- Tests use made-up names only. Never put a real person or fetched text into
  a test.
- Every action is a command with JSON output and, if it changes data, a dry
  run. See [docs/agent-first.md](docs/agent-first.md).
- A module named `*_commands.py` with a `register(registry)` function is
  found by itself.
- Code is published under [MIT](LICENSE).
