# Removing an avatar

A shared avatar is removed from the public library when the person asks for
it. Their estate or their representative can ask too. The rule is in the
[constitution](constitution.md), section 5.

## How to ask

1. Open the repository on GitHub and click "Issues".
2. Click "New issue".
3. Choose "Remove an avatar".
4. Fill in the avatar's name, say who you are, and write a short statement.
5. Tick the confirmation box and submit.

You need a GitHub account. An issue is public: do not write private details
or send identity documents in it. We do not publish an email address.

## What happens next

1. We may ask a question in the issue, to check that the request is real.
2. The avatar's folder is removed from `avatars/` in one commit.
3. The removal is logged in `avatars/REMOVED.md`: the date, the avatar, a
   short reason and the link of the issue.
4. The avatar is not accepted again for that person, unless they ask.

## What removal does not reach

- Copies that other people already downloaded or forked.
- A private library on a user's own computer. It is their own study
  (constitution, section 5).
- Earlier commits in the git history of the repository.

## For maintainers

Look first, then remove:

```
uv run mindavatar avatar remove --avatar-id <id> --reason "<short reason>" --issue-url <link> --dry-run
```

Run the same command without `--dry-run`. If it warns about a skill folder in
`.claude/skills/`, delete that folder too. Commit the deleted folders and
`avatars/REMOVED.md` together, in one commit. The reason is public.

To accept an avatar again after the person asks, delete its line from
`avatars/REMOVED.md`.

Tested 2026-12-22 on a made-up avatar.
